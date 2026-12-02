"""Landing check (B26): how did a flight end when Wingbits did not see it arrive?

The snapshot looks for a listed flight until the end of its expected time in the air. If
Wingbits never saw it on the ground at an airport, nobody knows how it ended: landed at its
destination, landed somewhere else (a diversion out of coverage), or still flying (late). A
flight that stops sending data looks the same in all three cases, so FR24 is asked, by id:

- landed at the planned destination: done (the daily closure then settles it for free);
- landed somewhere else, or on its way there: the engine gets FR24's news and records the
  diversion, even if Wingbits never saw the turn;
- still flying or not answered: asked again 45 minutes later, at most 3 times.

Cost: 2 credits per ended flight, 1 per live flight, 15 flights per request. A reserve of
credits is always left for the listing and the open alerts.

Calibration (``FR24_LANDING_CHECK``): ``all`` asks every such flight and records, in the
snapshot's stats, whether the free guess "last seen low and close to its destination = landed
there" was right. Once the numbers show it is, ``unclear`` asks only the flights the guess
cannot settle; ``off`` asks none.
"""

import logging
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.detection.engine import ProviderNews
from app.detection.geo import distance_nm
from app.pipeline import expected
from app.pipeline.assess import assess
from app.pipeline.confirm import ConfirmationResult, Suspect, fr24_signals
from app.pipeline.context import Context
from app.sources.http import SourceError
from app.storage import repo
from app.storage.tables import FlightRow

logger = logging.getLogger("landing")

LOOKBACK = timedelta(hours=18)
DUE_AFTER = timedelta(minutes=15)
"""Asked this long after the expected landing (a little late is normal)."""
HORIZON = timedelta(hours=6)
"""Flights that should have landed longer ago are left to the daily closure."""
AGAIN_AFTER = timedelta(minutes=45)
MAX_ASKS = 3
MAX_PER_RUN = 45  # 3 requests of 15
RESERVE = 300
"""FR24 credits of the day the check never touches (listing and open alerts)."""
NEAR_NM = 40
LOW_FT = 10000
MODES = ("all", "unclear", "off")


def guess_landed(session: Session, f: FlightRow, ctx: Context) -> bool:
    """The free guess: last seen low and close to its destination, so it landed there."""
    last = repo.last_position(session, f)
    dest = ctx.airports.get(f.destination_icao or "")
    if last is None or dest is None or dest.latitude is None:
        return False
    near = distance_nm(last.latitude, last.longitude, dest.latitude, dest.longitude) <= NEAR_NM
    return near and (last.on_ground or (last.altitude_ft or 0) <= LOW_FT)


def due(ctx: Context, session: Session, now: datetime) -> tuple[list[FlightRow], dict[int, bool]]:
    """Flights past their expected landing that nobody saw arriving, oldest first, with the
    free guess of each."""
    alerts = set(repo.open_event_flights(session))
    out, guesses = [], {}
    for f in repo.recent_flights(session, now - LOOKBACK):
        if f.landed_at is not None or f.ended or f.id in alerts:
            continue
        _, end = expected.airborne(f, ctx.airports)
        if not (end + DUE_AFTER <= now <= end + HORIZON):
            continue
        asks, last = ctx.landing_asked.get(f.id, (0, None))
        if asks >= MAX_ASKS or (last is not None and now - last < AGAIN_AFTER):
            continue
        guesses[f.id] = guess_landed(session, f, ctx)
        out.append(f)
    out.sort(key=lambda f: expected.airborne(f, ctx.airports)[1])
    return out, guesses


def check(ctx: Context, session: Session, now: datetime, run_id: int | None,
          errors: dict) -> dict | None:  # fmt: skip
    mode = ctx.settings.fr24_landing_check
    fr24 = ctx.sources.fr24
    if mode not in MODES:
        errors["landing"] = f"FR24_LANDING_CHECK must be one of {', '.join(MODES)}, not {mode!r}"
        return None
    if mode == "off" or fr24 is None:
        return None
    flights, guesses = due(ctx, session, now)
    stats = Counter()
    if mode == "unclear":
        stats["guessed_free"] = sum(guesses[f.id] for f in flights)
        flights = [f for f in flights if not guesses[f.id]]
    left = ctx.sources.budget.snapshot().get("fr24", {}).get("available", 0)
    flights = flights[: max(0, min(MAX_PER_RUN, int((left - RESERVE) // 2)))]
    if not flights:
        return dict(stats) or None
    for f in flights:
        asks, _ = ctx.landing_asked.get(f.id, (0, None))
        ctx.landing_asked[f.id] = (asks + 1, now)
    try:
        rows = {r.fr24_id: r for r in fr24.summaries_by_ids([f.fr24_id for f in flights])}
    except SourceError as exc:
        errors["fr24:landing"] = str(exc)
        return dict(stats) or None

    for f in flights:
        stats["asked"] += 1
        summary = rows.get(f.fr24_id)
        outcome = _outcome(f, summary)
        stats[outcome] += 1
        if guesses[f.id]:
            stats["guess_landed"] += 1
            stats["guess_right"] += outcome == "landed_planned"
        if summary is None:
            continue
        repo.apply_summary(f, summary)
        if outcome in ("landed_elsewhere", "diverting"):
            suspect = Suspect(f.callsign or f.fr24_id, f.fr24_id, f.icao24)
            result = ConfirmationResult(suspect, fr24=summary, signals=fr24_signals(summary))
            ctx.last_confirm[f.id] = now  # FR24 was just asked
            assess(ctx, session, f, now, run_id, errors, ProviderNews.from_confirmation(result))
            logger.info("landing check: %s %s %s", f.flight_number or f.callsign, outcome,
                        summary.actual_destination_icao)  # fmt: skip
    logger.info("landing check: %s", dict(stats))
    return dict(stats)


def _outcome(f: FlightRow, summary) -> str:
    if summary is None:
        return "no_answer"
    if summary.landed_at is not None:
        actual = summary.actual_destination_icao
        if actual is None:
            return "landed_unknown"
        return "landed_planned" if actual == f.destination_icao else "landed_elsewhere"
    if summary.diverted_to:
        return "diverting"
    return "ended_no_landing" if summary.ended else "still_flying"
