"""Closure (B21): once a day, settle every flight of the previous UTC day and score ourselves.

An aircraft takes off from where it landed. So for each flight of the day:

    arrival   Wingbits saw it on the ground at its planned destination      -> normal, free
    chain     the same aircraft's next flight (by registration) leaves from
              the planned destination                                        -> normal, free
    fr24      everything else is looked up on FR24 (2 credits a flight): the
              chain is broken (next flight from elsewhere), there is no next
              flight or no registration, Wingbits saw it land elsewhere, or
              we opened an alert on it (its outcome needs FR24's landing)

FR24's answer gives the category: normal, diverted (landed elsewhere) or returned (landed at
the origin). Then each flight is set next to our alert, as the old crosscheck did:

    detected     diverted/returned, alert opened before the landing (lead time in minutes)
    late         diverted/returned, alert only after the landing
    missed       diverted/returned, no alert
    false_alarm  normal, but we opened an alert
    ok           normal, no alert
    unknown      could not be settled (FR24 allowance used up)

and how many of the snapshots taken while it flew saw it (coverage).

It runs after CLOSURE_HOUR_UTC (10:00 UTC), when most aircraft have flown their first flight
of the next day; a day missed while the worker was stopped is closed later (up to 3 days
back). A day that started before the worker's first listing is skipped: it was only partly
watched.

    python -m app.pipeline.closure --day 2026-12-01    close that day now (asks before spending)
"""

import argparse
import logging
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.pipeline import coverage
from app.pipeline.context import Context
from app.sources.fr24 import MAX_VALUES_PER_QUERY
from app.sources.http import SourceError
from app.storage import repo
from app.storage.tables import (
    ClosureDayRow,
    ClosureFlightRow,
    EventRow,
    FlightRow,
    RunRow,
)

logger = logging.getLogger("closure")

CHAIN_WITHIN = timedelta(hours=30)
CREDITS_PER_FLIGHT = 2  # a landed flight on FR24 summary light
CATCH_UP_DAYS = 3  # a day missed while the worker was stopped is closed later


@dataclass
class Settled:
    settled_by: str  # arrival, chain, fr24, none
    chain: str  # linked, broken, no_next, no_registration
    next_origin: str | None
    actual: str | None
    category: str  # normal, diverted, returned, unknown


def chain_of(f: FlightRow, nxt: FlightRow | None) -> str:
    if not f.registration:
        return "no_registration"
    if nxt is None:
        return "no_next"
    return "linked" if nxt.origin_icao and nxt.origin_icao == f.destination_icao else "broken"


def category(origin: str | None, planned: str | None, actual: str | None) -> str:
    if not actual:
        return "unknown"
    if actual == origin:
        return "returned"
    return "normal" if actual == planned else "diverted"


def free_settle(f: FlightRow, nxt: FlightRow | None, has_event: bool) -> Settled | None:
    """Settled without FR24, or None when FR24 must be asked."""
    chain = chain_of(f, nxt)
    next_origin = nxt.origin_icao if nxt else None
    if f.landed_at and f.actual_destination_icao:  # FR24 already told us (listed after landing)
        cat = category(f.origin_icao, f.destination_icao, f.actual_destination_icao)
        return Settled("fr24", chain, next_origin, f.actual_destination_icao, cat)
    if has_event:
        return None
    if f.arrived_icao and f.arrived_icao == f.destination_icao:
        return Settled("arrival", chain, next_origin, f.arrived_icao, "normal")
    if chain == "linked" and not f.arrived_icao:
        return Settled("chain", chain, next_origin, f.destination_icao, "normal")
    return None


def judge(cat: str, event: EventRow | None, landed_at: datetime | None):
    """(outcome, lead minutes) for one flight."""
    if cat == "unknown":
        return "unknown", None
    if cat == "normal":
        # A holding alert that never pointed at another airport said only "circling near the
        # destination": true, not a false alarm.
        holding_only = event is not None and event.kind == "holding"
        return ("false_alarm" if event and not holding_only else "ok"), None
    if event is None:
        return "missed", None
    if landed_at is None:
        return "detected", None
    lead = round((landed_at - repo.utc(event.opened_at)).total_seconds() / 60, 1)
    return ("detected" if lead > 0 else "late"), lead


def close_day(ctx: Context, session: Session, day: date, airline: str, allowance: int,
              now: datetime, errors: dict) -> ClosureDayRow:  # fmt: skip
    flights = repo.flights_of_day(session, day, airline)
    nexts = repo.next_legs(session, flights, CHAIN_WITHIN)
    ids = [f.id for f in flights]
    events = {e.flight_id: e for e in session.scalars(
        select(EventRow).where(EventRow.flight_id.in_(ids)))} if ids else {}  # fmt: skip

    settled: dict[int, Settled] = {}
    ask: list[FlightRow] = []
    for f in flights:
        s = free_settle(f, nexts.get(f.id), f.id in events)
        if s is None:
            ask.append(f)
        else:
            settled[f.id] = s

    budget = ctx.sources.budget
    before = budget.buckets["fr24"].used if "fr24" in budget.buckets else 0
    spent = 0
    complete = True
    fr24 = ctx.sources.fr24
    by_id = {f.fr24_id: f for f in ask}
    to_ask = list(by_id)
    for i in range(0, len(to_ask), MAX_VALUES_PER_QUERY):
        chunk = to_ask[i : i + MAX_VALUES_PER_QUERY]
        if fr24 is None or spent + CREDITS_PER_FLIGHT * len(chunk) > allowance:
            complete = False
            break
        try:
            for summary in fr24.summaries_by_ids(chunk):
                if (f := by_id.get(summary.fr24_id)) is not None:
                    repo.apply_summary(f, summary)
        except SourceError as exc:
            errors["fr24"] = str(exc)
            complete = False
            break
        spent = int(budget.buckets["fr24"].used - before)
    for f in ask:
        nxt = nexts.get(f.id)
        actual = f.actual_destination_icao if f.landed_at else None
        settled[f.id] = Settled("fr24" if actual else "none", chain_of(f, nxt),
                                nxt.origin_icao if nxt else None, actual,
                                category(f.origin_icao, f.destination_icao, actual))  # fmt: skip

    cover = coverage.by_flight(session, ctx.airports, flights)
    session.execute(delete(ClosureFlightRow).where(ClosureFlightRow.day == day))
    day_row = session.get(ClosureDayRow, (day, airline)) or ClosureDayRow(day=day, airline=airline)
    session.add(day_row)
    categories: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    total_snaps = total_seen = 0
    for f in flights:
        s = settled[f.id]
        event = events.get(f.id)
        outcome, lead = judge(s.category, event, repo.utc(f.landed_at))
        right = None
        if event and event.airport_icao and s.category in ("diverted", "returned"):
            right = event.airport_icao == s.actual
        snaps, seen = cover.get(f.id, (0, 0))
        total_snaps, total_seen = total_snaps + snaps, total_seen + seen
        categories[s.category] += 1
        outcomes[outcome] += 1
        session.add(ClosureFlightRow(
            day=day, flight_id=f.id, settled_by=s.settled_by, chain=s.chain,
            next_origin_icao=s.next_origin, actual_icao=s.actual, category=s.category,
            outcome=outcome, event_id=event.id if event else None, lead_minutes=lead,
            airport_right=right, snapshots=snaps, seen=seen,
            coverage_pct=coverage.pct(snaps, seen),
        ))  # fmt: skip
    day_row.ran_at = now
    day_row.flights = len(flights)
    day_row.settled_free = sum(s.settled_by in ("arrival", "chain") for s in settled.values())
    day_row.checked = len(ask)
    day_row.unsettled = categories["unknown"]
    day_row.diverted, day_row.returned = categories["diverted"], categories["returned"]
    day_row.detected, day_row.late = outcomes["detected"], outcomes["late"]
    day_row.missed, day_row.false_alarms = outcomes["missed"], outcomes["false_alarm"]
    day_row.coverage_pct = coverage.pct(total_snaps, total_seen)
    day_row.credits = spent
    day_row.complete = complete
    day_row.error = errors.get("fr24", None if complete else "FR24 allowance used up")
    session.flush()
    logger.info("closure %s %s: %s flights, %s settled free, %s on FR24 (%s credits), "
                "%s diverted, %s returned, %s detected, %s missed, %s false alarms", airline, day,
                day_row.flights, day_row.settled_free, day_row.checked, spent, day_row.diverted,
                day_row.returned, day_row.detected, day_row.missed,
                day_row.false_alarms)  # fmt: skip
    return day_row


def due_day(session: Session, ctx: Context, now: datetime) -> date | None:
    """The oldest of the last ``CATCH_UP_DAYS`` UTC days not closed yet, once it is past
    CLOSURE_HOUR_UTC; only days that began after the worker's first listing (fully watched)."""
    if now.hour < ctx.settings.closure_hour_utc:
        return None
    started = repo.first_run_at(session, "listing")
    if started is None:
        return None
    for back in range(CATCH_UP_DAYS, 0, -1):
        day = now.date() - timedelta(days=back)
        if started > datetime.combine(day, datetime.min.time(), tzinfo=UTC):
            continue
        if not all(session.get(ClosureDayRow, (day, a)) for a in ctx.settings.airlines):
            return day
    return None


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
    day = due_day(session, ctx, now)
    if day is None:
        return None
    out = {"day": day.isoformat(), "airlines": {}}
    for airline in ctx.settings.airlines:
        if session.get(ClosureDayRow, (day, airline)):
            continue
        row = close_day(ctx, session, day, airline, ctx.settings.closure_max_credits, now, errors)
        out["airlines"][airline] = {"flights": row.flights, "checked": row.checked,
                                    "credits": row.credits}  # fmt: skip
    removed = repo.prune_positions(session, now)
    repo.prune_runs(session, now)
    out["pruned_positions"] = removed
    return out


def main(argv=None) -> int:
    from app.config import get_settings
    from app.sources.factory import build_sources
    from app.storage.db import session_scope

    p = argparse.ArgumentParser(description="Close one UTC day now")
    p.add_argument("--day", required=True, type=date.fromisoformat)
    p.add_argument("--yes", action="store_true", help="do not ask before spending FR24 credits")
    opts = p.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    ctx = Context(settings, build_sources(settings))
    cap = settings.closure_max_credits
    print(f"Closing {opts.day} for {', '.join(settings.airlines)}: FR24 is asked only for the "
          f"flights the chain cannot settle, 2 credits each, at most {cap} credits.")  # fmt: skip
    if not opts.yes and input("Spend FR24 credits now? [y/N] ").strip().lower() != "y":
        return 1
    now = datetime.now(UTC)
    with session_scope() as session:
        repo.load_budget(session, ctx.sources.budget)
        ctx.airports = repo.airports(session)
        errors: dict = {}
        for airline in settings.airlines:
            row = close_day(ctx, session, opts.day, airline, cap, now, errors)
            print(f"{airline} {opts.day}: {row.flights} flights, {row.settled_free} settled free, "
                  f"{row.checked} on FR24 ({row.credits} credits), {row.diverted} diverted, "
                  f"{row.returned} returned, {row.detected} detected, {row.missed} missed, "
                  f"{row.false_alarms} false alarms, coverage {row.coverage_pct}%")  # fmt: skip
        repo.save_budget(session, ctx.sources.budget, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
