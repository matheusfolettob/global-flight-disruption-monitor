"""Every read and write the cycle and the dashboard need. Works on Postgres and SQLite."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.detection.models import Basis, Closure, Event, Evidence, Kind, State
from app.sources.budget import Budget
from app.sources.models import AircraftState, Airport, Route
from app.sources.routebook import RouteBook, RouteRow
from app.storage.tables import (
    AirportRow,
    CellFlightRow,
    CellHourRow,
    CellRow,
    CellStatusRow,
    EventRow,
    FlightRow,
    PositionRow,
    RouteRowTable,
    SourceUsageRow,
)


def utc(dt: datetime | None) -> datetime | None:
    """SQLite drops the zone: treat naive values as UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


# --- airports ----------------------------------------------------------------------------


def airports(session: Session) -> dict[str, Airport]:
    rows = session.scalars(select(AirportRow))
    return {r.icao: Airport(r.icao, r.iata, r.name, r.latitude, r.longitude) for r in rows}


# --- route book ---------------------------------------------------------------------------


def route_book(session: Session) -> RouteBook:
    rows = {
        r.callsign: RouteRow(
            r.callsign, r.airline_icao, r.number, tuple(r.airport_codes.split("-"))
        )
        for r in session.scalars(select(RouteRowTable))
    }
    return RouteBook(rows, airports(session))


def routes_loaded_at(session: Session) -> datetime | None:
    return utc(session.scalar(select(func.max(RouteRowTable.loaded_at))))


# --- flights -----------------------------------------------------------------------------


def flight_for(session: Session, callsign: str, seen_at: datetime) -> FlightRow | None:
    return session.scalar(
        select(FlightRow).where(
            FlightRow.callsign == callsign, FlightRow.service_date == seen_at.date()
        )
    )


def upsert_flight(session: Session, state: AircraftState, route: Route | None) -> FlightRow:
    """The flight of this callsign today; created on first sight, route filled once."""
    row = flight_for(session, state.callsign, state.observed_at)
    if row is None:
        row = FlightRow(
            callsign=state.callsign,
            service_date=state.observed_at.date(),
            first_seen=state.observed_at,
            last_seen=state.observed_at,
        )
        session.add(row)
    row.icao24 = row.icao24 or state.icao24
    if utc(row.last_seen) < state.observed_at:
        row.last_seen = state.observed_at
    if route is not None and row.destination_icao is None:
        row.airline_icao = route.airline_icao
        row.flight_number = route.flight_number
        row.origin_icao = route.origin.icao
        row.destination_icao = route.destination.icao
        row.route_source = route.source
        row.route_plausible = route.plausible
        row.fr24_id = route.fr24_id
    session.flush()
    return row


def set_route(session: Session, row: FlightRow, route: Route) -> None:
    """Replace the flight's route (after a check with a provider)."""
    row.airline_icao = route.airline_icao or row.airline_icao
    row.flight_number = route.flight_number or row.flight_number
    row.origin_icao = route.origin.icao
    row.destination_icao = route.destination.icao
    row.route_source = route.source
    row.route_plausible = route.plausible
    row.fr24_id = route.fr24_id or row.fr24_id
    session.flush()


def route_of(row: FlightRow) -> Route | None:
    if not row.origin_icao or not row.destination_icao:
        return None
    return Route(
        callsign=row.callsign,
        source=row.route_source or "unknown",
        origin=Airport(row.origin_icao),
        destination=Airport(row.destination_icao),
        airline_icao=row.airline_icao,
        flight_number=row.flight_number,
        plausible=row.route_plausible,
        fr24_id=row.fr24_id,
    )


def known_routes(session: Session, callsigns: list[str], day: datetime) -> dict[str, Route]:
    """Routes already looked up today, so they are never looked up again."""
    if not callsigns:
        return {}
    rows = session.scalars(
        select(FlightRow).where(
            FlightRow.callsign.in_(callsigns),
            FlightRow.service_date == day.date(),
            FlightRow.destination_icao.is_not(None),
        )
    )
    return {r.callsign: route for r in rows if (route := route_of(r))}


# --- positions ---------------------------------------------------------------------------


def add_positions(session: Session, flight_id: int, states: list[AircraftState]) -> int:
    """Insert positions not stored yet (same flight, source and time). Returns how many."""
    if not states:
        return 0
    existing = set(
        session.execute(
            select(PositionRow.source, PositionRow.observed_at).where(
                PositionRow.flight_id == flight_id,
                PositionRow.observed_at >= min(s.observed_at for s in states),
            )
        ).all()
    )
    existing = {(src, utc(t)) for src, t in existing}
    added = 0
    for s in states:
        if (s.source, s.observed_at) in existing:
            continue
        existing.add((s.source, s.observed_at))
        session.add(
            PositionRow(
                flight_id=flight_id,
                source=s.source,
                observed_at=s.observed_at,
                latitude=s.latitude,
                longitude=s.longitude,
                on_ground=s.on_ground,
                altitude_ft=s.altitude_ft,
                ground_speed_kt=s.ground_speed_kt,
                heading_deg=s.heading_deg,
                vertical_rate_fpm=s.vertical_rate_fpm,
                squawk=s.squawk,
            )
        )
        added += 1
    session.flush()
    return added


def recent_track(
    session: Session,
    flight: FlightRow,
    since: datetime,
    until: datetime | None = None,
    live_only: bool = True,
) -> list[AircraftState]:
    """Positions since ``since``. ``live_only`` leaves out tracks fetched afterwards
    (sources ending in "-path"), which the detection must not mix with live points."""
    q = select(PositionRow).where(
        PositionRow.flight_id == flight.id, PositionRow.observed_at >= since
    )
    if live_only:
        q = q.where(PositionRow.source.not_like("%-path"))
    if until is not None:
        q = q.where(PositionRow.observed_at <= until)
    rows = session.scalars(q.order_by(PositionRow.observed_at))
    return [
        AircraftState(
            source=r.source,
            icao24=flight.icao24 or "",
            callsign=flight.callsign,
            latitude=r.latitude,
            longitude=r.longitude,
            observed_at=utc(r.observed_at),
            on_ground=r.on_ground,
            altitude_ft=r.altitude_ft,
            ground_speed_kt=r.ground_speed_kt,
            heading_deg=r.heading_deg,
            vertical_rate_fpm=r.vertical_rate_fpm,
            squawk=r.squawk,
        )
        for r in rows
    ]


def prune_positions(session: Session, now: datetime, keep_days: int = 7) -> int:
    """Delete positions older than ``keep_days``, except those of flights with an event."""
    with_event = select(EventRow.flight_id)
    result = session.execute(
        delete(PositionRow).where(
            PositionRow.observed_at < now - timedelta(days=keep_days),
            PositionRow.flight_id.not_in(with_event),
        )
    )
    return result.rowcount or 0


# --- events ------------------------------------------------------------------------------


def _evidence_json(items: tuple[Evidence, ...]) -> list[dict]:
    return [
        {
            "kind": e.kind,
            "at": e.at.isoformat(),
            "description": e.description,
            "airport_icao": e.airport_icao,
            "source": e.source,
        }
        for e in items
    ]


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
        ),
    )


def event_for(session: Session, flight_id: int) -> Event | None:
    row = session.scalar(select(EventRow).where(EventRow.flight_id == flight_id))
    return event_of(row) if row else None


def save_event(
    session: Session, flight_id: int, event: Event, reasons: tuple[str, ...], now: datetime
) -> EventRow:
    """Create or update the flight's event; each call with reasons adds a history entry."""
    row = session.scalar(select(EventRow).where(EventRow.flight_id == flight_id))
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
        entry = {
            "at": now.isoformat(),
            "state": event.state.value,
            "airport_icao": event.airport_icao,
            "basis": row.basis,
            "confidence": event.confidence,
            "reasons": list(reasons),
        }
        row.history = [*(row.history or []), entry]
    session.flush()
    return row


def open_events(session: Session) -> list[tuple[int, Event]]:
    rows = session.scalars(
        select(EventRow).where(EventRow.state != State.CLOSED.value).order_by(EventRow.opened_at)
    )
    return [(r.flight_id, event_of(r)) for r in rows]


def recent_events(session: Session, since: datetime, limit: int = 200) -> list[EventRow]:
    return list(
        session.scalars(
            select(EventRow)
            .where(EventRow.opened_at >= since)
            .order_by(EventRow.opened_at.desc())
            .limit(limit)
        )
    )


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


def usage_rows(session: Session) -> list[SourceUsageRow]:
    """Spending per source and period, newest period first."""
    return list(
        session.scalars(
            select(SourceUsageRow).order_by(SourceUsageRow.period_key.desc(), SourceUsageRow.source)
        )
    )


def counts(session: Session) -> dict[str, int]:
    return {
        "flights": session.scalar(select(func.count()).select_from(FlightRow)) or 0,
        "positions": session.scalar(select(func.count()).select_from(PositionRow)) or 0,
        "open_events": session.scalar(
            select(func.count()).select_from(EventRow).where(EventRow.state != "closed")
        )
        or 0,
    }


# --- coverage grid (B13) -----------------------------------------------------------------


def route_rows(session: Session) -> list[tuple[str, str | None, str]]:
    return list(
        session.execute(
            select(RouteRowTable.callsign, RouteRowTable.airline_icao, RouteRowTable.airport_codes)
        ).all()
    )


def record_cell_flights(session: Session, day, seen: dict[tuple[str, str], dict]) -> None:
    """``seen``: (cell, callsign) -> {"opensky": bool, "wingbits": bool, "low": bool}."""
    if not seen:
        return
    cells = {c for c, _ in seen}
    existing = {
        (r.cell, r.callsign): r
        for r in session.scalars(
            select(CellFlightRow).where(CellFlightRow.day == day, CellFlightRow.cell.in_(cells))
        )
    }
    for (cell, callsign), flags in seen.items():
        row = existing.get((cell, callsign))
        if row is None:
            session.add(CellFlightRow(cell=cell, day=day, callsign=callsign, **flags))
        else:
            row.opensky = row.opensky or flags["opensky"]
            row.wingbits = row.wingbits or flags["wingbits"]
            row.low = row.low or flags["low"]
    session.flush()


def add_cell_hours(session: Session, hour: datetime, counts: dict[str, dict]) -> None:
    """Adds ``counts`` (cell -> {opensky_all, opensky_low, lost, lost_low, found}) to the hour."""
    if not counts:
        return
    existing = {
        r.cell: r
        for r in session.scalars(
            select(CellHourRow).where(CellHourRow.hour == hour, CellHourRow.cell.in_(set(counts)))
        )
    }
    keys = ("opensky_all", "opensky_low", "lost", "lost_low", "found")
    for cell, c in counts.items():
        row = existing.get(cell)
        if row is None:
            session.add(CellHourRow(cell=cell, hour=hour, **{k: c.get(k, 0) for k in keys}))
        else:
            for k in keys:
                setattr(row, k, getattr(row, k) + c.get(k, 0))
    session.flush()


def observed_per_day(session: Session, since) -> dict[str, float]:
    """Different monitored flights per cell per day, over the days with data since ``since``."""
    days = session.scalar(
        select(func.count(func.distinct(CellFlightRow.day))).where(CellFlightRow.day >= since)
    )
    if not days:
        return {}
    rows = session.execute(
        select(CellFlightRow.cell, func.count())
        .where(CellFlightRow.day >= since)
        .group_by(CellFlightRow.cell)
    ).all()
    return {cell: n / days for cell, n in rows}


def save_scope(session: Session, cells, now: datetime) -> None:
    session.execute(delete(CellRow))
    for c in cells:
        session.add(
            CellRow(cell=c.cell, planned_routes=c.planned_routes,
                    observed_per_day=c.observed_per_day, airports=",".join(c.airports)[:400],
                    airlines=",".join(c.airlines)[:80], reason=c.reason, updated_at=now)
        )  # fmt: skip
    session.flush()


def scope_cells(session: Session) -> list[CellRow]:
    return list(session.scalars(select(CellRow)))


def prune_coverage(session: Session, now: datetime, keep_days: int = 14) -> None:
    cutoff = now - timedelta(days=keep_days)
    session.execute(delete(CellFlightRow).where(CellFlightRow.day < cutoff.date()))
    session.execute(delete(CellHourRow).where(CellHourRow.hour < cutoff))


def cell_24h(session: Session, cells: set[str], since: datetime) -> dict[str, dict]:
    """OpenSky aircraft and hole clues per cell since ``since`` (sums over the hours)."""
    if not cells:
        return {}
    rows = session.execute(
        select(CellHourRow.cell, func.sum(CellHourRow.opensky_all), func.sum(CellHourRow.lost),
               func.sum(CellHourRow.lost_low))
        .where(CellHourRow.hour >= since, CellHourRow.cell.in_(cells))
        .group_by(CellHourRow.cell)
    ).all()  # fmt: skip
    return {c: {"opensky": a or 0, "lost": b or 0, "lost_low": d or 0} for c, a, b, d in rows}


def cell_statuses(session: Session) -> dict[str, CellStatusRow]:
    return {r.cell: r for r in session.scalars(select(CellStatusRow))}


def save_cell_test(session: Session, cell: str, state, next_at: datetime, result: dict,
                   now: datetime) -> None:  # fmt: skip
    row = session.get(CellStatusRow, cell)
    if row is None:
        row = CellStatusRow(cell=cell, status="unknown", streak=0, tests=0)
        session.add(row)
    if row.status != state.status:
        row.changed_at = now
    row.status, row.candidate = state.status, state.candidate
    row.streak, row.tests = state.streak, state.tests
    row.last_test_at, row.next_test_at, row.last_result = now, next_at, result
    session.flush()
