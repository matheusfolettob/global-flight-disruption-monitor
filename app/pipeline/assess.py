"""One flight through the detection engine, with a confirmation call when the engine asks.

Used by the snapshot (every listed flight it saw: catches an aircraft on the ground at another
airport) and by the watch (every 2 minutes: the trajectory rule has enough positions there).
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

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
        repo.save_event(session, flight.id, event, tuple(reasons), now)
        logger.info("%s %s %s: %s", event.callsign, event.state, event.airport_icao,
                    "; ".join(reasons))  # fmt: skip
    if event is not None and current is None:
        _fetch_path(ctx, session, flight, run_id, errors)
    return Assessment(event, changed, asked)


def _fetch_path(ctx: Context, session: Session, flight: FlightRow, run_id, errors) -> None:
    """Once per alert: the track Wingbits kept, so the alert's map shows the whole flight."""
    wingbits = ctx.sources.wingbits
    if wingbits is None or not flight.icao24 or flight.id in ctx.with_path:
        return
    ctx.with_path.add(flight.id)
    try:
        repo.add_positions(session, flight.id, wingbits.path(flight.icao24), "path", run_id)
    except SourceError as exc:
        errors["wingbits:path"] = str(exc)
