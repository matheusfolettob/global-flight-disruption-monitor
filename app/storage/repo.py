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
    EventRow,
    FlightRow,
    PositionRow,
    RouteRowTable,
    SourceUsageRow,
    WatchRow,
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


# --- watched flights ---------------------------------------------------------------------

WATCH_HOURS = 12
CALLSIGN_RE = r"^[A-Z]{3}[A-Z0-9]{1,5}$"
"""ICAO callsign: 3-letter airline code + 1 to 5 letters/digits (RYR4AB, VLG2001, TAP1018)."""


def watch(session: Session, callsign: str, now: datetime) -> WatchRow:
    """Follow one flight by callsign for WATCH_HOURS (adding it again renews the time)."""
    import re

    callsign = callsign.strip().upper().replace(" ", "")
    if not re.match(CALLSIGN_RE, callsign):
        raise ValueError(f"not an ICAO callsign: {callsign!r} (e.g. RYR4AB, TAP1018)")
    row = session.get(WatchRow, callsign) or WatchRow(callsign=callsign, added_at=now)
    row.expires_at = now + timedelta(hours=WATCH_HOURS)
    session.add(row)
    session.flush()
    return row


def unwatch(session: Session, callsign: str) -> bool:
    row = session.get(WatchRow, callsign.strip().upper())
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def watched(session: Session, now: datetime) -> list[WatchRow]:
    return list(
        session.scalars(
            select(WatchRow).where(WatchRow.expires_at > now).order_by(WatchRow.added_at)
        )
    )
