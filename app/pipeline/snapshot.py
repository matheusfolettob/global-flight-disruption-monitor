"""Snapshot (B20): every 15 minutes, one look at every listed flight that may be in the air.

1. Flights to look for: listed in the last 12 hours, not seen arriving, inside their
   estimated airborne window (``expected``).
2. Where: the grid cells (150 nm, one Wingbits box each) crossed by their routes. Usually
   one or two requests: a request takes up to 80 boxes.
3. Each aircraft found is matched to its listed flight by transponder hex (callsign as a
   fallback) and stored. Aircraft of the airline that are not in the list are counted
   (``unlisted``): a free check that the FR24 list is complete. One still flying and still
   unlisted after a listing has covered the moment it was first seen is a real miss: it is
   looked up on FR24 by callsign (1 credit) and added to the list.
4. Per flight: takeoff and arrival as Wingbits saw them, clues -> watch list, and the
   detection engine (an aircraft on the ground at another airport is an alert).
5. Flights past their expected landing that nobody saw arriving: the landing check asks FR24
   how they ended (``landing``).
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.detection import clues
from app.detection.engine import DEFAULT as ENGINE_CFG
from app.detection.engine import ground_airport
from app.pipeline import expected, grid, landing
from app.pipeline.assess import assess
from app.pipeline.context import Context
from app.sources.convert import callsign_matches
from app.sources.http import SourceError
from app.sources.models import AircraftState
from app.sources.wingbits import AREAS_PER_BATCH
from app.storage import repo
from app.storage.tables import FlightRow, RunRow

logger = logging.getLogger("snapshot")

LOOKBACK = timedelta(hours=12)
LATE = timedelta(minutes=45)  # margin after a flight's expected landing for a position
LOOKUP_MAX = 15  # unlisted aircraft looked up on FR24 per snapshot (one request)
LOOKUP_BACK = timedelta(hours=6)


def route_cells(ctx: Context, f: FlightRow) -> frozenset[str]:
    key = (f.origin_icao or "", f.destination_icao or "")
    if key not in ctx.route_cells:
        a, b = ctx.airports.get(key[0]), ctx.airports.get(key[1])
        ctx.route_cells[key] = (
            frozenset(grid.cells_along(a.latitude, a.longitude, b.latitude, b.longitude))
            if a and b
            else frozenset()
        )
    return ctx.route_cells[key]


def latest_by_hex(batch: dict[str, list[AircraftState]]) -> list[AircraftState]:
    """Boxes overlap at their edges: one state per aircraft, the newest."""
    best: dict[str, AircraftState] = {}
    for states in batch.values():
        for s in states:
            if s.icao24 not in best or s.observed_at > best[s.icao24].observed_at:
                best[s.icao24] = s
    return list(best.values())


def same_flight(f: FlightRow, state: AircraftState, airports) -> bool:
    """Is this position from this listed flight, or from another flight of the same aircraft?

    An aircraft flies several flights a day and the airline gives each its own callsign
    (2026-12-01: EC-MEL's next flight was drawn on its earlier VY8534 BCN-ALG). So when both
    callsigns are known they must agree; without one, the position must fall inside the
    flight's expected time in the air (plus margin)."""
    if f.callsign and state.callsign:
        return f.callsign == state.callsign
    start = repo.utc(f.first_seen)
    _, end = expected.airborne(f, airports)
    if expected.departed(f) is None:
        end = start + expected.GATE_WAIT + expected.block(f, airports)
    return start <= state.observed_at <= end + LATE


def match(flights: list[FlightRow], state: AircraftState, airports) -> FlightRow | None:
    """The listed flight this aircraft is flying: same hex or callsign, and the same flight
    (``same_flight``); the latest first seen if several."""
    found = [f for f in flights
             if ((f.icao24 and f.icao24 == state.icao24) or
                 (state.callsign and f.callsign == state.callsign))
             and same_flight(f, state, airports)]  # fmt: skip
    return max(found, key=lambda f: repo.utc(f.first_seen)) if found else None


def arrival(f: FlightRow, previous, state: AircraftState, ctx: Context) -> str | None:
    """Airport the aircraft is on the ground at after flying (None before takeoff)."""
    icao = ground_airport([state], ctx.airports, ENGINE_CFG)
    if icao is None:
        return None
    flew = (previous is not None and not previous.on_ground) or expected.departed(f) is not None
    if icao == f.origin_icao and not flew:
        return None
    return icao


def observe(f: FlightRow, previous, state: AircraftState, ctx: Context) -> bool:
    """Takeoff and arrival as Wingbits saw them. True when the flight just arrived."""
    if not state.on_ground and f.departed_at is None:
        f.departed_at = state.observed_at
    if f.arrived_at is None and (icao := arrival(f, previous, state, ctx)) is not None:
        f.arrived_icao, f.arrived_at = icao, state.observed_at
        return True
    return False


def look_up_unlisted(ctx: Context, session: Session, states: list[AircraftState],
                     now: datetime, stats: dict, errors: dict) -> int:  # fmt: skip
    """Airline aircraft flying but missing from the list after a listing covered the moment
    they were first seen: ask FR24 by callsign and add them. Returns how many were added."""
    cursor = repo.listing_cursor(session)
    for cs in [c for c, t in ctx.unlisted.items() if now - t > LOOKBACK]:
        del ctx.unlisted[cs]
    due = []
    for s in states:
        first = ctx.unlisted.setdefault(s.callsign, s.observed_at)
        if cursor is not None and cursor >= first and s.callsign not in ctx.looked_up:
            due.append(s.callsign)
    due = due[:LOOKUP_MAX]
    if not due or ctx.sources.fr24 is None:
        return 0
    ctx.looked_up.update(due)
    try:
        rows = ctx.sources.fr24.summaries_by_callsigns(due, now - LOOKUP_BACK, now)
    except SourceError as exc:
        errors["fr24:unlisted"] = str(exc)
        return 0
    added = repo.upsert_summaries(session, rows, ctx.settings.airlines[0], now)
    stats["unlisted_looked_up"], stats["unlisted_added"] = len(due), added
    logger.info("unlisted: %s looked up on FR24, %s added to the list", len(due), added)
    return added


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
    stats = look(ctx, session, run, now, errors)
    checked = landing.check(ctx, session, now, run.id, errors)
    if checked:
        stats = {**(stats or {}), "landing_check": checked}
    return stats


def look(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict:
    """Steps 1-4: one Wingbits look at the flights that may be in the air."""
    wingbits = ctx.sources.wingbits
    if wingbits is None:
        errors["wingbits"] = "no WINGBITS_API_KEY: no positions"
        return {}
    candidates = repo.recent_flights(session, now - LOOKBACK)
    looking = [f for f in candidates if expected.maybe_airborne(f, ctx.airports, now)]
    cells = sorted(set().union(*(route_cells(ctx, f) for f in looking))) if looking else []
    stats = {"looking_for": len(looking), "cells": len(cells), "requests": 0, "seen": 0,
             "expected_airborne": 0, "seen_airborne": 0, "unlisted": [], "arrived": 0,
             "watches_opened": 0, "clues": {}, "events_changed": 0}  # fmt: skip
    if not cells:
        return stats
    try:
        batch = wingbits.flights_batch([grid.query_box(c) for c in cells])
    except SourceError as exc:
        errors["wingbits"] = str(exc)
        return stats
    stats["requests"] = -(-len(cells) // AREAS_PER_BATCH)

    airborne_now = {f.id for f in looking if expected.airborne(f, ctx.airports)[0] <= now}
    stats["expected_airborne"] = len(airborne_now)
    hexes = {f.icao24 for f in candidates if f.icao24}
    missing: list[AircraftState] = []

    def take(state: AircraftState) -> None:
        f = match(candidates, state, ctx.airports)
        if f is None:
            stats["unlisted"].append(state.callsign or state.icao24)
            if state.callsign and not state.on_ground:
                missing.append(state)
            return
        previous = repo.last_position(session, f, before=state.observed_at)
        if not repo.add_positions(session, f.id, [state], "snapshot", run.id):
            return  # the same position as last time: nothing new
        stats["seen"] += 1
        stats["seen_airborne"] += f.id in airborne_now
        stats["arrived"] += observe(f, previous, state, ctx)
        origin = ctx.airports.get(f.origin_icao or "")
        destination = ctx.airports.get(f.destination_icao or "")
        found = clues.find(state, previous, origin, destination)
        for c in found:
            stats["clues"][c.kind] = stats["clues"].get(c.kind, 0) + 1
        if found:
            detail = "; ".join(f"{c.kind}: {c.detail}" for c in found)
            _, opened = repo.start_watch(session, f.id, found[0].kind, detail, now)
            stats["watches_opened"] += opened
            if opened:
                logger.info("watch %s: %s", f.callsign, detail)
        stats["events_changed"] += assess(ctx, session, f, now, run.id, errors).changed

    for state in latest_by_hex(batch):
        if callsign_matches(state.callsign, ctx.settings.airlines) or state.icao24 in hexes:
            take(state)
    if look_up_unlisted(ctx, session, missing, now, stats, errors):
        candidates[:] = repo.recent_flights(session, now - LOOKBACK)
        stats["unlisted"] = [u for u in stats["unlisted"] if u not in {m.callsign for m in missing}]
        for state in missing:
            take(state)

    stats["unlisted_count"] = len(stats["unlisted"])
    stats["unlisted"] = sorted(stats["unlisted"])[:30]
    logger.info("snapshot: %s/%s expected airborne seen, %s cells in %s requests, %s unlisted, "
                "%s new watches", stats["seen_airborne"], stats["expected_airborne"],
                len(cells), stats["requests"], stats["unlisted_count"],
                stats["watches_opened"])  # fmt: skip
    return stats
