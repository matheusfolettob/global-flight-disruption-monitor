"""Snapshot (B20): every 15 minutes, one look at every listed flight that may be in the air.

1. Flights to look for: listed in the last 12 hours, not seen arriving, inside their
   estimated airborne window (``expected``).
2. Where: the grid cells (150 nm, one Wingbits box each) crossed by their routes. Usually
   one or two requests: a request takes up to 80 boxes.
3. Each aircraft found is matched to its listed flight by transponder hex (callsign as a
   fallback) and stored. Aircraft of the airline that are not in the list are counted
   (``unlisted``): a free check that the FR24 list is complete.
4. Per flight: arrival (on the ground at an airport after flying), clues -> watch list,
   and the detection engine (an aircraft on the ground at another airport is an alert).
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.detection import clues
from app.detection.engine import DEFAULT as ENGINE_CFG
from app.detection.engine import ground_airport
from app.pipeline import expected, grid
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


def match(flights: list[FlightRow], state: AircraftState) -> FlightRow | None:
    """The listed flight this aircraft is flying: same hex (or callsign), latest first seen
    before the position."""
    found = [f for f in flights if f.icao24 and f.icao24 == state.icao24]
    if not found and state.callsign:
        found = [f for f in flights if f.callsign == state.callsign]
    found = [f for f in found if repo.utc(f.first_seen) <= state.observed_at]
    return max(found, key=lambda f: repo.utc(f.first_seen)) if found else None


def arrival(f: FlightRow, previous, state: AircraftState, ctx: Context) -> str | None:
    """Airport the aircraft is on the ground at after flying (None before takeoff)."""
    icao = ground_airport([state], ctx.airports, ENGINE_CFG)
    if icao is None:
        return None
    flew = (previous is not None and not previous.on_ground) or f.takeoff_at is not None
    if icao == f.origin_icao and not flew:
        return None
    return icao


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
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
    for state in latest_by_hex(batch):
        mine = callsign_matches(state.callsign, ctx.settings.airlines)
        if not mine and state.icao24 not in hexes:
            continue
        f = match(candidates, state)
        if f is None:
            stats["unlisted"].append(state.callsign or state.icao24)
            continue
        previous = repo.last_position(session, f, before=state.observed_at)
        if not repo.add_positions(session, f.id, [state], "snapshot", run.id):
            continue  # the same position as last time: nothing new
        stats["seen"] += 1
        stats["seen_airborne"] += f.id in airborne_now

        if (icao := arrival(f, previous, state, ctx)) is not None:
            f.arrived_icao, f.arrived_at = icao, state.observed_at
            stats["arrived"] += 1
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

    stats["unlisted_count"] = len(stats["unlisted"])
    stats["unlisted"] = sorted(stats["unlisted"])[:30]
    logger.info("snapshot: %s/%s expected airborne seen, %s cells in %s requests, %s unlisted, "
                "%s new watches", stats["seen_airborne"], stats["expected_airborne"],
                len(cells), stats["requests"], stats["unlisted_count"],
                stats["watches_opened"])  # fmt: skip
    return stats
