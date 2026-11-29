"""Daily crosscheck against Flightradar24 (decision B15).

Once a day, after its flights have landed, every flight the airline operated on the previous
UTC day is read from FR24's flight summary. FR24 is the reference:

    diverted   landed somewhere other than the planned destination
    returned   landed back at the origin
    normal     landed at the planned destination

Each flight is then put next to what the system did with it:

    detected     diverted/returned, and we alerted before it landed (lead time in minutes)
    late         diverted/returned, our alert came only after the landing
    missed       diverted/returned, no alert at all
    false_alarm  normal, but we opened an alert
    ok           normal, no alert

and how much of its airborne time our free sources saw (OpenSky, Wingbits).

Cost: FR24 summary light, 2 credits per ended flight (about 1,400 for ~700 Vueling flights);
one run never spends more than CROSSCHECK_MAX_CREDITS. FR24 /api/usage (free) is read before
and after, so the stored cost is FR24's own count.

    python -m app.crosscheck                    keeps running: checks yesterday once a day
    python -m app.crosscheck --day 2026-11-29   checks that day now (asks before spending)
"""

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select

from app.config import Settings, get_settings
from app.sources.factory import build_sources
from app.sources.http import SourceError
from app.sources.models import FlightSummary
from app.storage.db import session_scope
from app.storage.tables import (
    CrosscheckFlightRow,
    CrosscheckRunRow,
    EventRow,
    FlightRow,
    PositionRow,
)

logger = logging.getLogger("crosscheck")

SLOT = timedelta(minutes=4)  # a slot with at least one position counts as seen
MARGIN = timedelta(minutes=10)


def category(s: FlightSummary) -> str | None:
    """None while the flight has not landed (it cannot be judged yet)."""
    if not s.landed_at:
        return None
    actual = s.actual_destination_icao or s.planned_destination_icao
    if actual and s.origin_icao and actual == s.origin_icao:
        return "returned"
    if actual and s.planned_destination_icao and actual != s.planned_destination_icao:
        return "diverted"
    return "normal"


def utc(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class Ours:
    opensky: int = 0
    wingbits: int = 0
    coverage: float | None = None
    event: EventRow | None = None


def what_we_had(session, s: FlightSummary) -> Ours:
    """Our positions and alert for this flight, matched by callsign and time."""
    out = Ours()
    if not s.callsign or not s.takeoff_at or not s.landed_at:
        return out
    start, end = s.takeoff_at - MARGIN, s.landed_at + MARGIN
    ids = list(session.scalars(select(FlightRow.id).where(FlightRow.callsign == s.callsign)))
    if not ids:
        return out
    times = []
    for source, at in session.execute(
        select(PositionRow.source, PositionRow.observed_at).where(
            PositionRow.flight_id.in_(ids),
            PositionRow.observed_at >= start,
            PositionRow.observed_at <= end,
        )
    ):
        base = source.split("-")[0]
        out.opensky += base == "opensky"
        out.wingbits += base == "wingbits"
        times.append(utc(at))
    airborne = s.landed_at - s.takeoff_at
    if airborne > timedelta(0):
        slots = {int((t - s.takeoff_at) / SLOT) for t in times if s.takeoff_at <= t <= s.landed_at}
        total = max(1, int(airborne / SLOT) + 1)
        out.coverage = round(100 * min(1.0, len(slots) / total), 1)
    events = session.scalars(
        select(EventRow)
        .where(EventRow.flight_id.in_(ids), EventRow.opened_at >= start, EventRow.opened_at <= end)
        .order_by(EventRow.opened_at)
    ).all()
    # A route corrected by FR24 (B11) means there was no alert in the end.
    events = [e for e in events if e.closure != "route_corrected"]
    out.event = events[0] if events else None
    return out


def judge(cat: str, ours: Ours, s: FlightSummary) -> tuple[str, float | None, bool | None]:
    e = ours.event
    if cat == "normal":
        return ("false_alarm" if e else "ok"), None, None
    if e is None:
        return "missed", None, None
    lead = round((s.landed_at - utc(e.opened_at)).total_seconds() / 60, 1)
    actual = s.actual_destination_icao or s.origin_icao
    right = e.airport_icao == actual if e.airport_icao else None
    return ("detected" if lead > 0 else "late"), lead, right


def run_day(
    settings: Settings, sources, day: date, airline: str, now: datetime
) -> CrosscheckRunRow:
    if sources.fr24 is None:
        raise RuntimeError("FR24_API_TOKEN is not set: the crosscheck needs Flightradar24")
    since = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    run = CrosscheckRunRow(day=day, airline=airline, ran_at=now, complete=True)
    before = _fr24_used(sources)
    # This run's allowance: CROSSCHECK_MAX_CREDITS, and never past the FR24 daily cap given
    # what FR24 says was already spent in the last 24 h (the worker spends some too).
    allowance = settings.crosscheck_max_credits
    if before is not None:
        allowance = min(allowance, max(0, settings.fr24_daily_credit_cap - before))
    bucket = sources.budget.buckets["fr24"]
    bucket.used, bucket.nominal, bucket.overrides = 0, allowance, {}
    try:
        flights = sources.fr24.summaries_by_operator(airline, since, since + timedelta(days=1))
    except SourceError as exc:
        flights, run.complete, run.error = [], False, str(exc)[:400]
        logger.warning("crosscheck %s %s stopped: %s", airline, day, exc)
    after = _fr24_used(sources)
    run.credits = after - before if before is not None and after is not None else int(bucket.used)

    rows, seen, cover = [], 0, []
    with session_scope() as session:
        for s in flights:
            cat = category(s)
            if cat is None:
                continue
            ours = what_we_had(session, s)
            outcome, lead, right = judge(cat, ours, s)
            e = ours.event
            rows.append(CrosscheckFlightRow(
                day=day, fr24_id=s.fr24_id, airline=airline, callsign=s.callsign,
                flight=s.flight, origin_icao=s.origin_icao,
                planned_icao=s.planned_destination_icao,
                actual_icao=s.actual_destination_icao or s.planned_destination_icao,
                takeoff_at=s.takeoff_at, landed_at=s.landed_at, category=cat, outcome=outcome,
                event_id=e.id if e else None, event_state=e.state if e else None,
                event_airport=e.airport_icao if e else None,
                opened_at=e.opened_at if e else None, confirmed_at=e.confirmed_at if e else None,
                lead_minutes=lead, airport_right=right, opensky_points=ours.opensky,
                wingbits_points=ours.wingbits, coverage_pct=ours.coverage,
            ))  # fmt: skip
            seen += (ours.opensky + ours.wingbits) > 0
            if ours.coverage is not None:
                cover.append(ours.coverage)
        run.flights = len(rows)
        for key in ("diverted", "returned"):
            setattr(run, key, sum(r.category == key for r in rows))
        for key, name in (("detected", "detected"), ("late", "late"), ("missed", "missed"),
                          ("false_alarms", "false_alarm")):  # fmt: skip
            setattr(run, key, sum(r.outcome == name for r in rows))
        run.seen_flights = seen
        run.coverage_pct = round(sum(cover) / len(cover), 1) if cover else None
        session.execute(delete(CrosscheckFlightRow).where(
            CrosscheckFlightRow.day == day, CrosscheckFlightRow.airline == airline))  # fmt: skip
        session.execute(delete(CrosscheckRunRow).where(
            CrosscheckRunRow.day == day, CrosscheckRunRow.airline == airline))  # fmt: skip
        session.add_all(rows)
        session.add(run)
    logger.info("crosscheck %s %s: %s flights, %s diverted, %s returned, %s detected, %s late, "
                "%s missed, %s false alarms, coverage %s%%, %s credits", airline, day,
                run.flights, run.diverted, run.returned, run.detected, run.late, run.missed,
                run.false_alarms, run.coverage_pct, run.credits)  # fmt: skip
    return run


def _fr24_used(sources) -> int | None:
    try:
        return int(sources.fr24.usage("24h").used)
    except (SourceError, ValueError, AttributeError):
        return None


def due_day(now: datetime, hour: int, first: date | None = None) -> date | None:
    """Yesterday (UTC), once the configured hour has passed, and not before `first`."""
    day = (now - timedelta(days=1)).date() if now.hour >= hour else None
    return None if day is None or (first is not None and day < first) else day


def main(argv=None) -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    args.add_argument("--day", help="check this UTC day now (YYYY-MM-DD)")
    args.add_argument("--yes", action="store_true", help="do not ask before spending credits")
    opts = args.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    if settings.run_mode != "live":
        print("RUN_MODE is not live: nothing to check.")
        return 1

    if opts.day:
        day = date.fromisoformat(opts.day)
        airlines = settings.airlines
        cap = settings.crosscheck_max_credits
        print(f"Crosscheck {day} for {', '.join(airlines)}: FR24 summary of every flight, "
              f"about 2 credits per flight, at most {cap} credits.")  # fmt: skip
        if not opts.yes and input("Spend FR24 credits now? [y/N] ").strip().lower() != "y":
            print("Nothing spent.")
            return 0
        for airline in airlines:
            run = run_day(settings, build_sources(settings), day, airline, datetime.now(UTC))
            print(f"{airline} {day}: {run.flights} flights | diverted {run.diverted} | "
                  f"returned {run.returned} | detected {run.detected} | late {run.late} | "
                  f"missed {run.missed} | false alarms {run.false_alarms} | "
                  f"coverage {run.coverage_pct}% | {run.credits} credits")  # fmt: skip
        return 0

    logger.info("crosscheck service: each day after %02d:00 UTC checks the previous day",
                settings.crosscheck_hour_utc)  # fmt: skip
    while True:
        now = datetime.now(UTC)
        day = due_day(now, settings.crosscheck_hour_utc, settings.crosscheck_first_day)
        if day is not None:
            for airline in settings.airlines:
                with session_scope() as session:
                    done = session.get(CrosscheckRunRow, (day, airline))
                if done is None:
                    try:
                        run_day(settings, build_sources(settings), day, airline, now)
                    except Exception:  # keep the service alive; the next hour tries again
                        logger.exception("crosscheck %s %s failed", airline, day)
        time.sleep(600)


if __name__ == "__main__":
    sys.exit(main())
