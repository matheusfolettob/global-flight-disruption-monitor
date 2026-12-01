"""Every read and write the jobs and the dashboard need. Works on Postgres and SQLite."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.detection.models import Basis, Closure, Event, Evidence, Kind, State
from app.sources.budget import Budget
from app.sources.models import AircraftState, Airport, FlightSummary, Route
from app.storage.tables import (
    AirportRow,
    EventRow,
    FlightRow,
    PositionRow,
    RunRow,
    SourceUsageRow,
    WatchRow,
)

LIVE_KINDS = ("snapshot", "watch")
"""Positions the detection may use. ``path`` (fetched afterwards) is only drawn on the map."""


def utc(dt: datetime | None) -> datetime | None:
    """SQLite drops the zone: treat naive values as UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


# --- airports ----------------------------------------------------------------------------


def airports(session: Session) -> dict[str, Airport]:
    rows = session.scalars(select(AirportRow))
    return {r.icao: Airport(r.icao, r.iata, r.name, r.latitude, r.longitude) for r in rows}


# --- flights (B19) -----------------------------------------------------------------------


def upsert_summaries(
    session: Session, rows: list[FlightSummary], airline: str, now: datetime
) -> int:
    """Store the FR24 list: new flights are added, known ones get FR24's newer facts.

    Returns how many flights are new."""
    if not rows:
        return 0
    known = {
        f.fr24_id: f
        for f in session.scalars(
            select(FlightRow).where(FlightRow.fr24_id.in_([r.fr24_id for r in rows]))
        )
    }
    new = 0
    for r in rows:
        f = known.get(r.fr24_id)
        if f is None:
            first_seen = r.first_seen or r.takeoff_at or now
            f = FlightRow(fr24_id=r.fr24_id, airline_icao=r.operating_as or airline,
                          first_seen=first_seen,
                          service_date=first_seen.date(), listed_at=now)  # fmt: skip
            session.add(f)
            known[r.fr24_id] = f
            new += 1
        apply_summary(f, r)
    session.flush()
    return new


def apply_summary(f: FlightRow, r: FlightSummary) -> None:
    """FR24's facts on our flight row; a missing value never erases a known one."""
    for attr, value in (
        ("callsign", r.callsign), ("flight_number", r.flight), ("registration", r.registration),
        ("icao24", r.icao24), ("aircraft_type", r.aircraft_type), ("origin_icao", r.origin_icao),
        ("destination_icao", r.planned_destination_icao),
        ("actual_destination_icao", r.actual_destination_icao),
        ("takeoff_at", r.takeoff_at), ("landed_at", r.landed_at),
    ):  # fmt: skip
        if value is not None:
            setattr(f, attr, value)
    f.ended = f.ended or r.ended


def route_of(f: FlightRow, airports_by_icao: dict[str, Airport] | None = None) -> Route | None:
    if not f.origin_icao or not f.destination_icao:
        return None
    aps = airports_by_icao or {}
    return Route(
        callsign=f.callsign or f.flight_number or f.fr24_id,
        origin=aps.get(f.origin_icao) or Airport(f.origin_icao),
        destination=aps.get(f.destination_icao) or Airport(f.destination_icao),
        flight_number=f.flight_number,
        fr24_id=f.fr24_id,
    )


def recent_flights(session: Session, since: datetime) -> list[FlightRow]:
    """Flights first seen since ``since`` and not yet seen arriving (candidates in the air)."""
    return list(
        session.scalars(
            select(FlightRow).where(FlightRow.first_seen >= since, FlightRow.arrived_at.is_(None))
        )
    )


def flights_of_day(session: Session, day, airline: str) -> list[FlightRow]:
    return list(
        session.scalars(
            select(FlightRow)
            .where(FlightRow.service_date == day, FlightRow.airline_icao == airline)
            .order_by(FlightRow.first_seen)
        )
    )


def next_legs(
    session: Session, flights: list[FlightRow], within: timedelta
) -> dict[int, FlightRow]:
    """For each flight, the same aircraft's next flight in the list (by registration)."""
    regs = {f.registration for f in flights if f.registration}
    if not regs:
        return {}
    start = min(utc(f.first_seen) for f in flights)
    end = max(utc(f.first_seen) for f in flights) + within
    by_reg: dict[str, list[FlightRow]] = {}
    for f in session.scalars(
        select(FlightRow)
        .where(FlightRow.registration.in_(regs), FlightRow.first_seen >= start,
               FlightRow.first_seen <= end)
        .order_by(FlightRow.first_seen)
    ):  # fmt: skip
        by_reg.setdefault(f.registration, []).append(f)
    out = {}
    for f in flights:
        start = utc(f.first_seen)
        later = [n for n in by_reg.get(f.registration, [])
                 if start < utc(n.first_seen) <= start + within]  # fmt: skip
        if later:
            out[f.id] = later[0]
    return out


# --- positions (B20) ---------------------------------------------------------------------


def add_positions(
    session: Session, flight_id: int, states: list, kind: str, run_id: int | None
) -> int:
    """Insert positions not stored yet (same flight, time and kind). Returns how many.

    ``states``: ``AircraftState`` or ``TrackPoint`` (a path has no ground flag)."""
    if not states:
        return 0
    existing = {
        utc(t)
        for t in session.scalars(
            select(PositionRow.observed_at).where(
                PositionRow.flight_id == flight_id,
                PositionRow.kind == kind,
                PositionRow.observed_at >= min(s.observed_at for s in states),
            )
        )
    }
    added = 0
    for s in states:
        if s.observed_at in existing:
            continue
        existing.add(s.observed_at)
        session.add(
            PositionRow(
                flight_id=flight_id, run_id=run_id, kind=kind, observed_at=s.observed_at,
                latitude=s.latitude, longitude=s.longitude,
                on_ground=getattr(s, "on_ground", False), altitude_ft=s.altitude_ft,
                ground_speed_kt=s.ground_speed_kt, heading_deg=s.heading_deg,
                vertical_rate_fpm=getattr(s, "vertical_rate_fpm", None),
                squawk=getattr(s, "squawk", None),
            )
        )  # fmt: skip
        added += 1
    session.flush()
    return added


def _state(r: PositionRow, f: FlightRow) -> AircraftState:
    return AircraftState(
        source=f"wingbits-{r.kind}", icao24=f.icao24 or "", callsign=f.callsign,
        latitude=r.latitude, longitude=r.longitude, observed_at=utc(r.observed_at),
        on_ground=r.on_ground, altitude_ft=r.altitude_ft, ground_speed_kt=r.ground_speed_kt,
        heading_deg=r.heading_deg, vertical_rate_fpm=r.vertical_rate_fpm, squawk=r.squawk,
    )  # fmt: skip


def track(session: Session, f: FlightRow, since: datetime) -> list[AircraftState]:
    """Live positions (snapshot and watch) of one flight since ``since``, oldest first."""
    rows = session.scalars(
        select(PositionRow)
        .where(PositionRow.flight_id == f.id, PositionRow.observed_at >= since,
               PositionRow.kind.in_(LIVE_KINDS))
        .order_by(PositionRow.observed_at)
    )  # fmt: skip
    return [_state(r, f) for r in rows]


def last_position(session: Session, f: FlightRow, before: datetime | None = None):
    q = select(PositionRow).where(PositionRow.flight_id == f.id, PositionRow.kind.in_(LIVE_KINDS))
    if before is not None:
        q = q.where(PositionRow.observed_at < before)
    row = session.scalar(q.order_by(PositionRow.observed_at.desc()).limit(1))
    return _state(row, f) if row else None


def prune_positions(session: Session, now: datetime, keep_days: int = 14) -> int:
    """Delete positions older than ``keep_days``, except those of flights with an alert."""
    with_event = select(EventRow.flight_id)
    result = session.execute(
        delete(PositionRow).where(
            PositionRow.observed_at < now - timedelta(days=keep_days),
            PositionRow.flight_id.not_in(with_event),
        )
    )
    return result.rowcount or 0


# --- watches (B20) -----------------------------------------------------------------------


def active_watches(session: Session) -> list[WatchRow]:
    return list(
        session.scalars(select(WatchRow).where(WatchRow.ended_at.is_(None)).order_by(WatchRow.id))
    )


def start_watch(session: Session, flight_id: int, reason: str, detail: str, now: datetime):
    """Open a watch for the flight, or refresh the open one. Returns (watch, opened)."""
    row = session.scalar(
        select(WatchRow).where(WatchRow.flight_id == flight_id, WatchRow.ended_at.is_(None))
    )
    if row is not None:
        row.last_clue_at = now
        row.detail = detail[:300]
        session.flush()
        return row, False
    row = WatchRow(flight_id=flight_id, reason=reason, detail=detail[:300], started_at=now,
                   last_clue_at=now)  # fmt: skip
    session.add(row)
    session.flush()
    return row, True


def end_watch(row: WatchRow, reason: str, now: datetime) -> None:
    row.ended_at, row.end_reason = now, reason


# --- events ------------------------------------------------------------------------------


def _evidence_json(items: tuple[Evidence, ...]) -> list[dict]:
    return [
        {"kind": e.kind, "at": e.at.isoformat(), "description": e.description,
         "airport_icao": e.airport_icao, "source": e.source}
        for e in items
    ]  # fmt: skip


def event_of(row: EventRow) -> Event:
    return Event(
        callsign=row.callsign,
        origin_icao=row.origin_icao,
        planned_destination_icao=row.planned_destination_icao,
        state=State(row.state),
        kind=Kind(row.kind),
        opened_at=utc(row.opened_at),
        last_data_at=utc(row.last_data_at),
        airport_icao=row.airport_icao,
        basis=Basis(row.basis) if row.basis else None,
        confidence=row.confidence,
        flight_number=row.flight_number,
        icao24=row.icao24,
        confirmed_at=utc(row.confirmed_at),
        landed_at=utc(row.landed_at),
        landed_icao=row.landed_icao,
        closed_at=utc(row.closed_at),
        closure=Closure(row.closure) if row.closure else None,
        evidence=tuple(
            Evidence(
                e["kind"],
                datetime.fromisoformat(e["at"]),
                e["description"],
                e.get("airport_icao"),
                e.get("source"),
            )
            for e in row.evidence or []
        ),  # fmt: skip
    )


def event_row(session: Session, flight_id: int) -> EventRow | None:
    return session.scalar(select(EventRow).where(EventRow.flight_id == flight_id))


def save_event(
    session: Session, flight_id: int, event: Event, reasons: tuple[str, ...], now: datetime
) -> EventRow:
    """Create or update the flight's event; each call with reasons adds a history entry."""
    row = event_row(session, flight_id)
    if row is None:
        row = EventRow(flight_id=flight_id, history=[])
        session.add(row)
    for name in (
        "callsign", "flight_number", "icao24", "origin_icao", "planned_destination_icao",
        "airport_icao", "confidence", "opened_at", "confirmed_at", "landed_at",
        "landed_icao", "closed_at", "last_data_at",
    ):  # fmt: skip
        setattr(row, name, getattr(event, name))
    row.state, row.kind = event.state.value, event.kind.value
    row.basis = event.basis.value if event.basis else None
    row.closure = event.closure.value if event.closure else None
    row.evidence = _evidence_json(event.evidence)
    if reasons:
        entry = {"at": now.isoformat(), "state": event.state.value,
                 "airport_icao": event.airport_icao, "basis": row.basis,
                 "confidence": event.confidence, "reasons": list(reasons)}  # fmt: skip
        row.history = [*(row.history or []), entry]
    session.flush()
    return row


def open_event_flights(session: Session) -> list[int]:
    return list(session.scalars(select(EventRow.flight_id).where(EventRow.state != "closed")))


# --- runs --------------------------------------------------------------------------------


def start_run(session: Session, job: str, now: datetime) -> RunRow:
    row = RunRow(job=job, started_at=now, stats={}, spent={}, errors={})
    session.add(row)
    session.flush()
    return row


def last_run(session: Session, job: str, ok_only: bool = False) -> RunRow | None:
    q = select(RunRow).where(RunRow.job == job)
    if ok_only:
        q = q.where(RunRow.ok.is_(True))
    return session.scalar(q.order_by(RunRow.started_at.desc()).limit(1))


def listing_cursor(session: Session) -> datetime | None:
    """Where the list is complete up to: the furthest window end a listing got through, even
    one that failed halfway (it stores the end of its last good window)."""
    ends = [
        datetime.fromisoformat(u)
        for row in session.scalars(
            select(RunRow)
            .where(RunRow.job == "listing")
            .order_by(RunRow.started_at.desc())
            .limit(20)
        )  # fmt: skip
        if (u := (row.stats or {}).get("until"))
    ]
    return max(ends, default=None)


def first_run_at(session: Session, job: str) -> datetime | None:
    return utc(session.scalar(select(func.min(RunRow.started_at)).where(RunRow.job == job)))


def snapshot_runs(session: Session, since: datetime, until: datetime) -> list[RunRow]:
    """Successful snapshots between two times (the clock the coverage is measured on)."""
    return list(
        session.scalars(
            select(RunRow)
            .where(RunRow.job == "snapshot", RunRow.ok.is_(True), RunRow.started_at >= since,
                   RunRow.started_at <= until)
            .order_by(RunRow.started_at)
        )
    )  # fmt: skip


def seen_in_runs(session: Session, run_ids: list[int]) -> dict[int, set[int]]:
    """Flight id -> the snapshot runs (of ``run_ids``) in which Wingbits saw it."""
    out: dict[int, set[int]] = {}
    if not run_ids:
        return out
    for flight_id, run_id in session.execute(
        select(PositionRow.flight_id, PositionRow.run_id).where(
            PositionRow.run_id.in_(run_ids), PositionRow.kind == "snapshot"
        )
    ):
        out.setdefault(flight_id, set()).add(run_id)
    return out


def prune_runs(session: Session, now: datetime, keep_days: int = 30) -> None:
    session.execute(delete(RunRow).where(RunRow.started_at < now - timedelta(days=keep_days)))


# --- budget ------------------------------------------------------------------------------


def load_budget(session: Session, budget: Budget) -> None:
    """After a restart, start each bucket from what was already spent this period."""
    for source, bucket in budget.buckets.items():
        budget._bucket(source)  # roll the period first
        row = session.get(SourceUsageRow, (source, bucket.key))
        if row is not None:
            budget.sync(source, row.used)


def save_budget(session: Session, budget: Budget, now: datetime) -> None:
    for source in list(budget.buckets):
        bucket = budget._bucket(source)
        row = session.get(SourceUsageRow, (source, bucket.key))
        if row is None:
            row = SourceUsageRow(source=source, period_key=bucket.key, unit=bucket.unit)
            session.add(row)
        row.used, row.limit, row.updated_at = bucket.used, bucket.limit, now
    session.flush()
