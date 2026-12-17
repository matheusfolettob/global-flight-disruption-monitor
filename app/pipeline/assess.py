"""One flight through the detection engine, with a confirmation call when the engine asks.

Used by the snapshot (every listed flight it saw: catches an aircraft on the ground at another
airport) and by the watch (every 2 minutes: the trajectory rule has enough positions there).
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app import notify
from app.detection.engine import ProviderNews, evaluate, expire
from app.detection.models import Event, State
from app.pipeline.confirm import CONFIRM_EVERY, Suspect, confirm
from app.pipeline.context import Context
from app.sources.http import SourceError
from app.storage import repo
from app.storage.tables import FlightRow

logger = logging.getLogger("detection")

TRACK = timedelta(minutes=30)


@dataclass(frozen=True)
class Assessment:
    event: Event | None
    changed: bool
    confirmed: bool  # a confirmation call was made


def assess(
    ctx: Context, session: Session, flight: FlightRow, now: datetime, run_id: int | None,
    errors: dict, news: ProviderNews | None = None,
) -> Assessment:  # fmt: skip
    """``news``: what a provider already said about this flight (the landing check)."""
    route = repo.route_of(flight, ctx.airports)
    if route is None:
        return Assessment(None, False, False)
    positions = repo.track(session, flight, now - TRACK)
    row = repo.event_row(session, flight.id)
    current = repo.event_of(row) if row else None

    decision = evaluate(route, positions, ctx.airports, current, now, news)
    event, reasons = decision.event, list(decision.reasons)
    asked = False
    if decision.ask_providers and event is not None and event.state != State.CLOSED:
        last = ctx.last_confirm.get(flight.id)
        if last is None or now - last >= CONFIRM_EVERY:
            ctx.last_confirm[flight.id] = now
            asked = True
            # Once a provider confirmed the airport, only the landing is missing: FR24 alone.
            wingbits = None if event.provider_confirmed else ctx.sources.wingbits
            result = confirm(Suspect(route.callsign, flight.fr24_id, flight.icao24),
                             ctx.sources.fr24, wingbits)  # fmt: skip
            errors.update({f"confirm:{k}": v for k, v in result.errors.items()})
            if result.fr24 is not None:
                repo.apply_summary(flight, result.fr24)
            again = evaluate(route, positions, ctx.airports, event, now,
                             ProviderNews.from_confirmation(result))  # fmt: skip
            event = again.event
            reasons += list(again.reasons)
    if event is not None and event.state != State.CLOSED:
        expired = expire(event, now)
        if expired is not event:
            event = expired
            reasons.append("no data for 3 hours: closed")

    changed = event is not None and event != current
    if changed:
        saved = repo.save_event(session, flight.id, event, tuple(reasons), now)
        logger.info("%s %s %s: %s", event.callsign, event.state, event.airport_icao,
                    "; ".join(reasons))  # fmt: skip
        _email(ctx, flight, current, event, positions, saved.id, errors)
    if event is not None and current is None:
        _fetch_path(ctx, session, flight, run_id, errors, "open", now)
    if event is not None and event.state in ENDED and (current is None or
                                                      current.state not in ENDED):  # fmt: skip
        _fetch_path(ctx, session, flight, run_id, errors, "end", now)
    return Assessment(event, changed, asked)


def _email(ctx: Context, flight: FlightRow, before: Event | None, after: Event, positions,
           event_id: int, errors: dict) -> None:  # fmt: skip
    """The alert e-mail this change deserves (B29), if e-mails are on."""
    kind = notify.kind_to_send(before, after)
    if kind is None or ctx.mailer is None:
        return
    last = max(positions, key=lambda p: p.observed_at) if positions else None
    msg = notify.build(kind, after, ctx.airports, fr24_id=flight.fr24_id,
                       registration=flight.registration, last=last,
                       dashboard_url=ctx.settings.dashboard_url, event_id=event_id)  # fmt: skip
    notify.deliver(ctx.mailer, msg, errors)


ENDED = (State.LANDED, State.CLOSED)
PATH_MARGIN = timedelta(minutes=30)


def _fetch_path(ctx: Context, session: Session, flight: FlightRow, run_id, errors, stage: str,
                now: datetime) -> None:  # fmt: skip
    """The track Wingbits kept for this aircraft (1 request), twice per alert: when it opens,
    so its map shows the flight so far, and when it lands or closes, so the whole flight is
    kept for a recheck. Only points of this flight are stored: the aircraft may already be
    flying its next one (2026-12-01, EC-MEL)."""
    wingbits = ctx.sources.wingbits
    key = (flight.id, stage)
    if wingbits is None or not flight.icao24 or key in ctx.with_path:
        return
    ctx.with_path.add(key)
    start = (repo.utc(flight.takeoff_at) or repo.utc(flight.departed_at)
             or repo.utc(flight.first_seen)) - PATH_MARGIN  # fmt: skip
    end = (repo.utc(flight.landed_at) or repo.utc(flight.arrived_at) or now) + PATH_MARGIN
    try:
        points = [p for p in wingbits.path(flight.icao24) if start <= p.observed_at <= end]
        repo.add_positions(session, flight.id, points, "path", run_id)
    except SourceError as exc:
        errors["wingbits:path"] = str(exc)
