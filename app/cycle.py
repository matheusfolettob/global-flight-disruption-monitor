"""The cycle: every 2 minutes, one pass through the flow, then wait for the next.

    python -m app.cycle            # runs until stopped (docker-compose service "worker")
    python -m app.cycle --once     # one pass, then exit

One pass:
1. Positions of the monitored airlines (OpenSky, Wingbits if it fails).
1b. Coverage grid (B13): scope of cells where the airlines fly (hourly); Wingbits asked only
    for cells where it was shown to add aircraft (collect) and for cells due a test (probe);
    monitored flights per cell and source, OpenSky counts and hole clues per cell.
2. Routes for callsigns seen for the first time today (route book, FR24 if missing).
3. Store flights and new positions.
4. Detection for every flight with a route, and for open events of flights out of sight.
4b. Route check (B11): a suspect whose route came from the routes file is checked with
    FR24 first. Same route -> go on; other route -> corrected, no alert; no answer -> held.
5. Confirmation for suspects, at most every CONFIRM_EVERY_MINUTES per flight.
6. Store events that changed, the budget, and a line in the cycles table.

A failing source never stops the pass; an error is logged and stored with the cycle.
"""

import argparse
import logging
import signal
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.coverage import footprint, grid, observe, plan, status
from app.coverage.grid import cell_of
from app.detection.engine import ProviderNews, evaluate, expire
from app.detection.models import Closure, State
from app.flows import confirmation, positions, routes, verify
from app.sources.convert import callsign_matches
from app.sources.factory import Sources, build_sources
from app.sources.http import SourceError
from app.sources.models import AircraftState
from app.sources.routebook import RouteBook
from app.storage import repo
from app.storage.db import session_scope
from app.storage.tables import CycleRow, FlightRow

logger = logging.getLogger("cycle")

TRACK_MINUTES = 30
CONFIRM_EVERY_MINUTES = 10
VERIFY_EVERY_MINUTES = 10
ROUTES_MAX_AGE = timedelta(hours=24)
SCOPE_EVERY = timedelta(hours=1)


@dataclass
class CycleState:
    """What the worker keeps in memory between passes (all of it can be rebuilt)."""

    book: RouteBook | None = None
    book_loaded_at: datetime | None = None
    airports: dict = field(default_factory=dict)
    last_confirm: dict[int, datetime] = field(default_factory=dict)
    last_verify: dict[int, datetime] = field(default_factory=dict)
    tracked: set[int] = field(default_factory=set)
    """Flights whose track Wingbits already sent (asked once per flight)."""
    last_prune: datetime | None = None
    last_usage_sync: datetime | None = None
    collect_at: datetime | None = None
    probe_at: datetime | None = None
    tracker: observe.Tracker = field(default_factory=observe.Tracker)
    plan: dict | None = None
    plan_for: datetime | None = None
    scope: set[str] = field(default_factory=set)
    scope_at: datetime | None = None


def _sync_usage(sources: Sources, st: CycleState, now: datetime, errors: dict) -> None:
    """Free calls, once an hour: trust what FR24 and Wingbits say we spent."""
    if st.last_usage_sync and now - st.last_usage_sync < timedelta(hours=1):
        return
    st.last_usage_sync = now
    for name in ("fr24", "wingbits"):
        client = getattr(sources, name)
        if client is None:
            continue
        try:
            client.usage()
        except Exception as exc:
            errors[f"usage:{name}"] = str(exc)


def _reload_reference(session: Session, settings: Settings, st: CycleState, now: datetime):
    """Airports once; routes from the table, downloading the file again after 24 h."""
    if not st.airports:
        st.airports = repo.airports(session)
    loaded = repo.routes_loaded_at(session)
    if loaded is None or now - loaded > ROUTES_MAX_AGE:
        try:
            from app.sources.routebook import download
            from app.storage import routes as routes_loader

            count = routes_loader.load(
                session, download(settings.routes_url), settings.airlines, now
            )
            logger.info("routes file reloaded: %s routes", count)
            loaded = now
        except Exception as exc:  # keep yesterday's routes rather than none
            logger.warning("routes file reload failed: %s", exc)
    if st.book is None or st.book_loaded_at != loaded:
        st.book = repo.route_book(session)
        st.book.airports = st.airports
        st.book_loaded_at = loaded


def _check_route(sources: Sources, flight_id: int, route, st: CycleState, now: datetime):
    """FR24 route check, at most every VERIFY_EVERY_MINUTES per flight (None = not now)."""
    last = st.last_verify.get(flight_id)
    if last and now - last < timedelta(minutes=VERIFY_EVERY_MINUTES):
        return None
    st.last_verify[flight_id] = now
    return verify.check_route(route, sources.fr24)


def _refresh_scope(session, settings, st: CycleState, now) -> None:
    """B13: cells where the airlines fly, rebuilt hourly and when the routes file changes."""
    if st.plan is None or st.plan_for != st.book_loaded_at:
        st.plan = footprint.planned(repo.route_rows(session), st.airports)
        st.plan_for, st.scope_at = st.book_loaded_at, None
    if st.scope_at is None or now - st.scope_at >= SCOPE_EVERY:
        observed = repo.observed_per_day(session, (now - timedelta(days=7)).date())
        cells = footprint.scope(st.plan, observed, settings.scope_min_routes,
                                settings.scope_min_flights_per_day)  # fmt: skip
        repo.save_scope(session, cells, now)
        st.scope, st.scope_at = {c.cell for c in cells}, now


def _wingbits_grid(session, settings, sources: Sources, st: CycleState, collected, now,
                   errors) -> dict:  # fmt: skip
    """B13 phases 2-3: collect the cells where Wingbits adds aircraft; test the cells due."""
    if sources.wingbits is None or sources.opensky is None or collected.source != "opensky":
        return {}
    if not st.scope:
        return {}
    scope_rows = repo.scope_cells(session)
    statuses = repo.cell_statuses(session)
    bucket = sources.budget.buckets.get("wingbits")
    stretch = plan.pace(bucket.used, bucket.limit, now) if bucket else 1.0
    last24 = repo.cell_24h(session, st.scope, now - timedelta(hours=24))
    opensky_by_cell: dict[str, list] = {}
    for s in sources.opensky.last_states:
        cell = cell_of(s.latitude, s.longitude)
        if cell in st.scope:
            opensky_by_cell.setdefault(cell, []).append(s)

    asks = []
    if plan.due(st.collect_at, plan.COLLECT_EVERY, now, stretch):
        cells = plan.collect_cells(scope_rows, statuses)
        st.collect_at = now
        if cells:
            asks.append(("collect", cells))
    learning = plan.learning(scope_rows, statuses)
    every = plan.PROBE_EVERY_WHILE_LEARNING if learning else plan.PROBE_EVERY
    if plan.due(st.probe_at, every, now, stretch):
        taken = set(asks[0][1]) if asks else set()
        cells = plan.probe_cells(scope_rows, statuses, last24, now, exclude=taken)
        st.probe_at = now
        if cells:
            asks.append(("probe", cells))

    out = {"stretch": round(stretch, 2), "learning": learning, "requests": 0, "collect": 0,
           "probe": 0, "status_changes": 0, "added_aircraft": 0}  # fmt: skip
    for kind, cells in asks:
        try:
            batch = sources.wingbits.flights_batch([grid.query_box(c) for c in cells])
        except SourceError as exc:
            errors[f"wingbits:{kind}"] = str(exc)
            continue
        out["requests"] += 1
        out[kind] = len(cells)
        mine = [s for states in batch.values() for s in states
                if callsign_matches(s.callsign, settings.airlines)]  # fmt: skip
        known = {s.callsign for s in collected.states}
        out["added_aircraft"] += len({s.callsign for s in mine} - known)
        collected.states.extend(mine)
        for cell in cells:
            seen_24h = last24.get(cell, {}).get("opensky", 0)
            result = status.classify(cell, opensky_by_cell.get(cell, []), batch.get(cell, []),
                                     settings.airlines, seen_24h)  # fmt: skip
            prev = statuses.get(cell)
            before = (status.CellState(prev.status, prev.candidate, prev.streak, prev.tests)
                      if prev else status.CellState())  # fmt: skip
            new, next_at = status.apply(before, result, now)
            out["status_changes"] += new.status != before.status
            repo.save_cell_test(session, cell, new, next_at, result.as_dict(), now)
    return out


def _coverage_grid(session, settings, sources: Sources, st: CycleState, collected, now) -> dict:
    """B13: record what each source saw in each cell, and the hole clues (no API call)."""
    seen: dict[tuple[str, str], dict] = {}
    for s in collected.states:  # monitored aircraft only, from every source
        if not s.callsign:
            continue
        flags = seen.setdefault((cell_of(s.latitude, s.longitude), s.callsign),
                                {"opensky": False, "wingbits": False, "low": False})  # fmt: skip
        source = s.source.split("-")[0]
        if source in ("opensky", "wingbits"):
            flags[source] = True
        flags["low"] = flags["low"] or observe.is_low(s)
    repo.record_cell_flights(session, now.date(), seen)

    opensky = (
        sources.opensky.last_states if sources.opensky and collected.source == "opensky" else []
    )
    clues = []
    if opensky:
        counts = observe.opensky_counts(opensky, st.scope)
        monitored = {
            s.callsign: s for s in opensky if callsign_matches(s.callsign, settings.airlines)
        }
        clues = st.tracker.update(now, monitored)
        for clue in clues:
            c = counts.setdefault(clue.cell, {})
            key = "found" if clue.kind == "found" else "lost_low" if clue.low else "lost"
            c[key] = c.get(key, 0) + 1
            if key == "lost_low":
                c["lost"] = c.get("lost", 0) + 1
        repo.add_cell_hours(session, now.replace(minute=0, second=0, microsecond=0), counts)
    return {"scope_cells": len(st.scope), "cells_with_monitored": len({c for c, _ in seen}),
            "lost": sum(c.kind == "lost" for c in clues),
            "found": sum(c.kind == "found" for c in clues)}  # fmt: skip


def _confirm(sources: Sources, flight_id: int, event, route, st: CycleState, now: datetime):
    last = st.last_confirm.get(flight_id)
    if last and now - last < timedelta(minutes=CONFIRM_EVERY_MINUTES):
        return None
    st.last_confirm[flight_id] = now
    suspect = confirmation.Suspect(
        callsign=event.callsign,
        planned_destination_icao=event.planned_destination_icao,
        icao24=event.icao24,
        flight_number=event.flight_number,
        origin_icao=route.origin.icao,
        route_verified=verify.is_verified(route),
    )
    with_track = flight_id not in st.tracked
    result = confirmation.confirm(suspect, sources.fr24, sources.aeroapi, sources.wingbits,
                                  with_track=with_track)  # fmt: skip
    if with_track and result.track:
        st.tracked.add(flight_id)
    return result


def _from_track(point, flight: FlightRow) -> AircraftState:
    return AircraftState(
        source=f"{point.source}-path",
        icao24=flight.icao24 or "",
        callsign=flight.callsign,
        latitude=point.latitude,
        longitude=point.longitude,
        observed_at=point.observed_at,
        on_ground=False,
        altitude_ft=point.altitude_ft,
        ground_speed_kt=point.ground_speed_kt,
        heading_deg=point.heading_deg,
    )


def run_once(settings: Settings, sources: Sources, st: CycleState, now: datetime | None = None):
    now = now or datetime.now(UTC)
    started = time.monotonic()
    errors: dict[str, str] = {}
    stats = {"new_routes": 0, "positions_added": 0, "confirmations": 0, "events_changed": 0}
    checks = {"routes_checked": 0, "routes_corrected": 0, "held": 0}

    with session_scope() as session:
        repo.load_budget(session, sources.budget)  # spent so far survives a restart
        _reload_reference(session, settings, st, now)
    _sync_usage(sources, st, now, errors)

    collected = positions.collect(settings.airlines, positions.default_fetchers(sources, settings))
    errors.update(collected.errors)
    with session_scope() as session:
        _refresh_scope(session, settings, st, now)
        cover = _wingbits_grid(session, settings, sources, st, collected, now, errors)
        cover["grid"] = _coverage_grid(session, settings, sources, st, collected, now)
    latest: dict[str, AircraftState] = collected.by_callsign

    with session_scope() as session:
        known = repo.known_routes(session, list(latest), now)
        found = routes.identify(latest, st.book, sources.fr24, known)
        errors.update({f"routes:{k}": v for k, v in found.errors.items()})
        stats["new_routes"] = len(found.routes)
        all_routes = {**known, **found.routes}

        seen_flights: dict[int, tuple] = {}
        for callsign, state in latest.items():
            flight = repo.upsert_flight(session, state, all_routes.get(callsign))
            stats["positions_added"] += repo.add_positions(session, flight.id, [state])
            route = repo.route_of(flight)
            if route is not None:
                seen_flights[flight.id] = (flight, route)

        # Open events of flights no longer in the feed still need closing or a landing.
        for flight_id, _ in repo.open_events(session):
            if flight_id not in seen_flights:
                flight = session.get(FlightRow, flight_id)
                route = repo.route_of(flight) if flight else None
                if route is not None:
                    seen_flights[flight_id] = (flight, route)

        for flight_id, (flight, route) in seen_flights.items():
            track = repo.recent_track(session, flight, now - timedelta(minutes=TRACK_MINUTES))
            current = repo.event_for(session, flight_id)
            decision = evaluate(route, track, st.airports, current, now)
            event, reasons = decision.event, list(decision.reasons)
            ask = decision.ask_providers

            # 4b. No alert on a route that only came from the routes file (B11).
            if event is not None and not verify.is_verified(route):
                check = _check_route(sources, flight_id, route, st, now)
                if check is not None and check.verified:
                    checks["routes_checked"] += 1
                    repo.set_route(session, flight, check.route)
                    old_route, route = route, check.route
                    if check.changed:
                        checks["routes_corrected"] += 1
                        logger.info("%s route corrected by FR24: %s-%s was %s-%s",
                                    route.callsign, route.origin.icao, route.destination.icao,
                                    old_route.origin.icao, old_route.destination.icao)  # fmt: skip
                        if current is not None:  # an alert opened on the wrong route
                            event = replace(current, state=State.CLOSED, closed_at=now,
                                            closure=Closure.ROUTE_CORRECTED)  # fmt: skip
                            reasons = [f"route corrected by FR24 to {route.origin.icao}-"
                                       f"{route.destination.icao}: no diversion"]  # fmt: skip
                            ask = False
                        else:
                            decision = evaluate(route, track, st.airports, None, now)
                            event, reasons = decision.event, list(decision.reasons)
                            ask = decision.ask_providers
                elif current is None:
                    checks["held"] += 1
                    logger.info("%s held: route not checked (%s)", route.callsign,
                                check.error if check else "checked recently")  # fmt: skip
                    event, reasons, ask = None, [], False

            if ask and event is not None and event.state != State.CLOSED:
                result = _confirm(sources, flight_id, event, route, st, now)
                if result is not None:
                    stats["confirmations"] += 1
                    if result.track:  # Wingbits path: kept for the alert's map
                        stats["positions_added"] += repo.add_positions(
                            session, flight_id, [_from_track(p, flight) for p in result.track]
                        )
                    for name, msg in result.errors.items():
                        errors[f"confirm:{name}"] = msg
                    news = ProviderNews.from_confirmation(result)
                    again = evaluate(route, track, st.airports, event, now, news)
                    event = again.event
                    reasons += list(again.reasons)
            if event is not None and event.state != State.CLOSED:
                expired = expire(event, now)
                if expired is not event:
                    event = expired
                    reasons.append("no data for 3 hours: closed")
            if event is not None and event != current:
                repo.save_event(session, flight_id, event, tuple(reasons), now)
                stats["events_changed"] += 1
                logger.info("%s %s %s: %s", event.callsign, event.state, event.airport_icao,
                            "; ".join(reasons))  # fmt: skip

        if st.last_prune is None or now - st.last_prune > timedelta(hours=24):
            removed = repo.prune_positions(session, now)
            repo.prune_coverage(session, now)
            st.last_prune = now
            if removed:
                logger.info("pruned %s old positions", removed)

        repo.save_budget(session, sources.budget, now)
        session.add(
            CycleRow(
                started_at=now,
                finished_at=now + timedelta(seconds=time.monotonic() - started),
                position_source=collected.source,
                aircraft=len(latest),
                errors=errors,
                route_checks=checks,
                coverage=cover,
                **stats,
            )
        )
    logger.info(
        "cycle: %s aircraft from %s, %s new routes, %s positions, %s confirmations, "
        "%s events changed, route checks %s%s",
        len(latest), collected.source, stats["new_routes"], stats["positions_added"],
        stats["confirmations"], stats["events_changed"], checks,
        f", errors: {list(errors)}" if errors else "",
    )  # fmt: skip
    return stats, errors


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Collection cycle")
    parser.add_argument("--once", action="store_true", help="one pass, then exit")
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    if settings.run_mode != "live":
        raise SystemExit("RUN_MODE is not 'live' in .env: the cycle only runs with real sources.")
    sources = build_sources(settings)
    logger.info("sources: %s · airlines: %s", ", ".join(sources.configured()),
                ", ".join(settings.airlines))  # fmt: skip
    st = CycleState()
    interval = settings.opensky_interval_seconds
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True
        logger.info("stopping after this pass")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while True:
        began = time.monotonic()
        try:
            run_once(settings, sources, st)
        except Exception:
            logger.exception("cycle failed; next pass in %s s", interval)
        if args.once or stopping:
            return
        while not stopping and time.monotonic() - began < interval:
            time.sleep(1)
        if stopping:
            return


if __name__ == "__main__":
    main()
