"""Watch (B20): every 2 minutes, only the flights on the watch list.

A flight joins the list with a clue from the snapshot, or with an open alert. One Wingbits
request covers up to 80 watched flights: a 150 nm box around each one's last position (moved
along its heading when the position is a few minutes old). With a position every 2 minutes,
the engine's trajectory rule can work, and a confirmation is asked when it opens an alert.

A flight leaves the list when its alert closes, when it is seen on the ground at its planned
destination, when it has had no clue and no open alert for WATCH_CLEAR_MINUTES, or when it
has not been seen for an hour without an open alert.

If Wingbits spending runs ahead of the month, the interval stretches by the same factor.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.detection import clues
from app.detection.geo import destination as move
from app.detection.models import State
from app.pipeline.assess import assess
from app.pipeline.context import Context
from app.pipeline.snapshot import observe, same_flight
from app.sources.http import SourceError
from app.sources.models import AircraftState
from app.sources.wingbits import AREAS_PER_BATCH
from app.storage import repo
from app.storage.tables import FlightRow, RunRow

logger = logging.getLogger("watch")

BOX_NM = 150
DEAD_RECKON_AFTER = timedelta(minutes=4)
MAX_DEAD_RECKON_NM = 300
LOST_AFTER = timedelta(hours=1)
CLUE_LOOKBACK = timedelta(minutes=12)


def box(alias: str, last: AircraftState, now: datetime) -> dict:
    lat, lon = last.latitude, last.longitude
    age = now - last.observed_at
    if age > DEAD_RECKON_AFTER and last.ground_speed_kt and last.heading_deg is not None:
        dist = min(last.ground_speed_kt * age.total_seconds() / 3600, MAX_DEAD_RECKON_NM)
        lat, lon = move(lat, lon, last.heading_deg, dist)
    return {"alias": alias, "by": "box", "la": round(lat, 4), "lo": round(lon, 4),
            "w": BOX_NM, "h": BOX_NM, "unit": "nm"}  # fmt: skip


def pick(states: list[AircraftState], f: FlightRow, airports) -> AircraftState | None:
    """This flight's aircraft in the box, if it is still flying this flight (same callsign)."""
    mine = [s for s in states
            if ((f.icao24 and s.icao24 == f.icao24) or (f.callsign and s.callsign == f.callsign))
            and same_flight(f, s, airports)]  # fmt: skip
    return max(mine, key=lambda s: s.observed_at, default=None)


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
    wingbits = ctx.sources.wingbits
    if wingbits is None:
        return None
    watches = {w.flight_id: w for w in repo.active_watches(session)}
    for flight_id in repo.open_event_flights(session):
        if flight_id not in watches:
            watches[flight_id], _ = repo.start_watch(session, flight_id, "alert", "open alert", now)
    if not watches:
        return None
    stretch = ctx.sources.budget.pace("wingbits")
    every = timedelta(minutes=ctx.settings.watch_every_minutes) * stretch
    if ctx.last_watch_at is not None and now - ctx.last_watch_at < every - timedelta(seconds=5):
        return None
    ctx.last_watch_at = now

    flights = {fid: session.get(FlightRow, fid) for fid in watches}
    lasts = {fid: repo.last_position(session, f) for fid, f in flights.items() if f is not None}
    areas = [box(f"f{fid}", last, now) for fid, last in lasts.items() if last is not None]
    stats = {"watched": len(watches), "requests": 0, "seen": 0, "stretch": round(stretch, 2),
             "confirmations": 0, "events_changed": 0, "ended": {}}  # fmt: skip
    batch: dict[str, list[AircraftState]] = {}
    if areas:
        try:
            batch = wingbits.flights_batch(areas)
            stats["requests"] = -(-len(areas) // AREAS_PER_BATCH)
        except SourceError as exc:
            errors["wingbits"] = str(exc)

    for fid, watch in watches.items():
        f = flights.get(fid)
        if f is None:
            repo.end_watch(watch, "flight_gone", now)
            continue
        state = pick(batch.get(f"f{fid}", []), f, ctx.airports)
        if state is not None:
            previous = lasts.get(fid)
            if repo.add_positions(session, fid, [state], "watch", run.id):
                stats["seen"] += 1
                observe(f, previous, state, ctx)
        result = assess(ctx, session, f, now, run.id, errors)
        stats["confirmations"] += result.confirmed
        stats["events_changed"] += result.changed
        if reason := end_reason(ctx, session, f, watch, result.event, now):
            repo.end_watch(watch, reason, now)
            stats["ended"][reason] = stats["ended"].get(reason, 0) + 1
            logger.info("watch %s ended: %s", f.callsign, reason)
    return stats


def end_reason(ctx: Context, session: Session, f: FlightRow, watch, event, now) -> str | None:
    open_alert = event is not None and event.state != State.CLOSED
    if event is not None and event.state == State.CLOSED:
        return "alert_closed"
    if open_alert:
        return None
    if f.arrived_at is not None and f.arrived_icao == f.destination_icao:
        return "arrived"
    last = repo.last_position(session, f)
    if last is None or now - last.observed_at > LOST_AFTER:
        return "lost"
    earlier = repo.last_position(session, f, before=last.observed_at - CLUE_LOOKBACK)
    still = clues.find(last, earlier, ctx.airports.get(f.origin_icao or ""),
                       ctx.airports.get(f.destination_icao or ""))  # fmt: skip
    if still:
        watch.last_clue_at = now
        watch.detail = "; ".join(f"{c.kind}: {c.detail}" for c in still)[:300]
        return None
    if now - repo.utc(watch.last_clue_at) >= timedelta(minutes=ctx.settings.watch_clear_minutes):
        return "clear"
    return None
