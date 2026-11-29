"""Consultas de leitura para a API do painel (pacote 4).

Só leem o banco; quem grava é o ciclo de alertas (``app.alerts.cycle``).
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, aliased

from app.api.schemas import (
    AirportOut,
    AlertDetail,
    AlertItem,
    EvidenceOut,
    LiveFlight,
    PositionOut,
    StateChangeOut,
    Summary,
)
from app.domain.enums import AlertStatus, IngestionStatus, ValueSource
from app.domain.models import confidence_band
from app.repositories import models as m

# Which collection method a stored position comes from, by the provider that sent it.
METHOD_BY_POSITION_PROVIDER = {
    "opensky": "hybrid",
    "flightradar24": "fr24",
    "simulator": "simulator",
}


def _airport(a: m.Airport | None) -> AirportOut | None:
    if a is None:
        return None
    return AirportOut(
        icao=a.icao_code, iata=a.iata_code, name=a.name, latitude=a.latitude, longitude=a.longitude
    )


def summary(
    session: Session,
    methods: list[str] | None = None,
    airlines: list[str] | None = None,
) -> Summary:
    """Header counters. flights_tracked here is the last run's count; /summary replaces it
    with the map's airborne flights so both show the same number."""
    last_run = session.scalar(
        select(m.IngestionRun)
        .where(
            m.IngestionRun.status != IngestionStatus.RUNNING,
            # The 1-minute follow-up cycles only read a few flights: not a full count.
            # Extra searches (an airline just turned on) do count as a cycle.
            func.coalesce(m.IngestionRun.collection_method, "").not_like("%-follow-up"),
        )
        .order_by(m.IngestionRun.started_at.desc())
        .limit(1)
    )
    active_stmt = (
        select(func.count()).select_from(m.Alert).where(m.Alert.status == AlertStatus.ACTIVE)
    )
    if methods or airlines is not None:
        active_stmt = active_stmt.join(m.FlightEvent, m.Alert.event_id == m.FlightEvent.id)
    if methods:
        active_stmt = active_stmt.where(m.FlightEvent.collection_method.in_(methods))
    if airlines is not None:
        active_stmt = active_stmt.join(m.Flight, m.FlightEvent.flight_id == m.Flight.id).where(
            m.Flight.airline_code.in_(airlines)
        )
    active = session.scalar(active_stmt)
    return Summary(
        flights_tracked=last_run.flights_requested if last_run else 0,
        active_alerts=active or 0,
        last_cycle_at=last_run.finished_at if last_run else None,
        last_cycle_status=last_run.status.value if last_run else None,
        last_cycle_credits=last_run.credits_estimated if last_run else None,
        credits_last_hour=session.scalar(
            select(func.sum(m.IngestionRun.credits_estimated)).where(
                m.IngestionRun.started_at >= datetime.now(UTC) - timedelta(hours=1)
            )
        ),
    )


def credits_since(session: Session, since: datetime) -> int:
    """FR24 credits our own cycles spent since a moment (FR24's meter can lag)."""
    total = session.scalar(
        select(func.sum(m.IngestionRun.credits_estimated)).where(m.IngestionRun.started_at >= since)
    )
    return int(total or 0)


def _base_query():
    origin = aliased(m.Airport)
    planned = aliased(m.Airport)
    candidate = aliased(m.Airport)
    landing = aliased(m.Airport)
    last_data = (
        select(func.max(m.FlightSnapshot.observed_at))
        .where(m.FlightSnapshot.flight_id == m.Flight.id)
        .correlate(m.Flight)
        .scalar_subquery()
    )
    stmt = (
        select(m.Alert, m.FlightEvent, m.Flight, origin, planned, candidate, landing, last_data)
        .join(m.FlightEvent, m.Alert.event_id == m.FlightEvent.id)
        .join(m.Flight, m.FlightEvent.flight_id == m.Flight.id)
        .join(origin, m.Flight.origin_airport_id == origin.id)
        .outerjoin(planned, m.FlightEvent.planned_destination_airport_id == planned.id)
        .outerjoin(candidate, m.FlightEvent.candidate_airport_id == candidate.id)
        .outerjoin(landing, m.FlightEvent.actual_landing_airport_id == landing.id)
    )
    return stmt


def _last_position(session: Session, flight_id: uuid.UUID) -> PositionOut | None:
    p = _last_position_row(session, flight_id)
    return _position(p) if p else None


def _last_position_row(session: Session, flight_id: uuid.UUID) -> m.FlightPosition | None:
    return session.scalar(
        select(m.FlightPosition)
        .where(m.FlightPosition.flight_id == flight_id)
        .order_by(m.FlightPosition.observed_at.desc())
        .limit(1)
    )


# Short name of the provider of a position, shown on the flight card.
SOURCE_BY_PROVIDER = {"flightradar24": "fr24", "opensky": "opensky", "simulator": "simulator"}


def _provider_sources(session: Session) -> dict[uuid.UUID, str]:
    return {
        p.id: SOURCE_BY_PROVIDER.get(p.code, p.code) for p in session.scalars(select(m.Provider))
    }


def _details(session: Session, flight_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Callsign, registration, aircraft type, squawk, takeoff and ETA from each flight's
    latest snapshot that has them (one query for all flights)."""
    if not flight_ids:
        return {}
    has_details = func.coalesce(
        m.FlightSnapshot.registration, m.FlightSnapshot.aircraft_type, m.FlightSnapshot.callsign
    ).is_not(None)
    rows = session.scalars(
        select(m.FlightSnapshot)
        .where(m.FlightSnapshot.flight_id.in_(flight_ids))
        .ext(distinct_on(m.FlightSnapshot.flight_id))
        .order_by(
            m.FlightSnapshot.flight_id,
            has_details.desc(),
            m.FlightSnapshot.observed_at.desc(),
        )
    ).all()
    return {
        s.flight_id: {
            "callsign": s.callsign,
            "registration": s.registration,
            "aircraft_type": s.aircraft_type,
            "squawk": s.squawk,
            "takeoff_at": s.actual_departure_at,
            "eta": s.estimated_arrival_at,
        }
        for s in rows
    }


def _position(p: m.FlightPosition) -> PositionOut:
    return PositionOut(
        observed_at=p.observed_at,
        latitude=p.latitude,
        longitude=p.longitude,
        altitude_ft=p.altitude_ft,
        on_ground=p.on_ground,
        ground_speed_kt=p.ground_speed_kt,
        heading_deg=p.heading_deg,
        vertical_rate_fpm=p.vertical_rate_fpm,
    )


def _item(session: Session, row) -> AlertItem:
    alert, event, flight, origin, planned, candidate, landing, last_data_at = row
    last = _last_position_row(session, flight.id)
    return AlertItem(
        **_details(session, [flight.id]).get(flight.id, {}),
        source=_provider_sources(session).get(last.provider_id) if last else None,
        id=alert.id,
        status=alert.status.value,
        airline_code=flight.airline_code,
        flight_number=flight.flight_number,
        operational_date=flight.operational_date,
        event_type=event.type.value,
        state=event.state.value,
        origin=_airport(origin),
        planned_destination=_airport(planned),
        candidate_airport=_airport(candidate),
        # Só o aeroporto informado (pelo provedor ou visto no solo) é confirmado.
        candidate_confirmed=event.candidate_airport_source == ValueSource.OBSERVED,
        confidence=float(event.confidence) if event.confidence is not None else None,
        confidence_band=(b.value if (b := confidence_band(event.confidence)) else None),
        actual_landing_airport=_airport(landing),
        actual_landing_at=event.actual_landing_at,
        detected_at=event.detected_at,
        opened_at=alert.opened_at,
        closes_at=alert.closes_at,
        closed_at=alert.closed_at,
        closure_reason=event.closure_reason.value if event.closure_reason else None,
        last_data_at=last_data_at,
        position=_position(last) if last else None,
        collection_method=event.collection_method,
    )


def list_alerts(
    session: Session,
    status: AlertStatus | None = None,
    airline: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 500,
    method: str | None = None,
    methods: list[str] | None = None,
    airlines: list[str] | None = None,
) -> list[AlertItem]:
    stmt = _base_query()
    if airlines is not None:
        stmt = stmt.where(m.Flight.airline_code.in_(airlines))
    if method:
        stmt = stmt.where(m.FlightEvent.collection_method == method)
    if methods:
        stmt = stmt.where(m.FlightEvent.collection_method.in_(methods))
    if status is not None:
        stmt = stmt.where(m.Alert.status == status)
    if airline:
        stmt = stmt.where(m.Flight.airline_code == airline.upper())
    if date_from:
        stmt = stmt.where(m.Alert.opened_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
        stmt = stmt.where(m.Alert.opened_at < end)
    stmt = stmt.order_by(m.Alert.opened_at.desc()).limit(limit)
    return [_item(session, row) for row in session.execute(stmt)]


def get_alert(session: Session, alert_id: uuid.UUID) -> AlertDetail | None:
    row = session.execute(_base_query().where(m.Alert.id == alert_id)).first()
    if row is None:
        return None
    item = _item(session, row)
    event: m.FlightEvent = row[1]
    track = session.scalars(
        select(m.FlightPosition)
        .where(m.FlightPosition.flight_id == event.flight_id)
        .order_by(m.FlightPosition.observed_at)
    ).all()
    airport_ids = {c.candidate_airport_id for c in event.state_changes} | {
        e.airport_id for e in event.evidence
    }
    airport_ids.discard(None)
    airports = (
        {a.id: a for a in session.scalars(select(m.Airport).where(m.Airport.id.in_(airport_ids)))}
        if airport_ids
        else {}
    )
    return AlertDetail(
        **item.model_dump(),
        track=[_position(p) for p in track],
        timeline=[
            StateChangeOut(
                changed_at=c.changed_at,
                from_state=c.from_state.value if c.from_state else None,
                to_state=c.to_state.value,
                candidate_icao=(
                    airports[c.candidate_airport_id].icao_code if c.candidate_airport_id else None
                ),
                candidate_confirmed=c.candidate_airport_source == ValueSource.OBSERVED,
                confidence=float(c.confidence) if c.confidence is not None else None,
                reason=c.reason,
            )
            for c in sorted(event.state_changes, key=lambda c: c.changed_at)
        ],
        evidence=[
            EvidenceOut(
                kind=e.kind.value,
                source=e.source.value,
                observed_at=e.observed_at,
                airport_icao=airports[e.airport_id].icao_code if e.airport_id else None,
                description=e.description,
            )
            for e in sorted(event.evidence, key=lambda e: e.observed_at)
        ],
    )


def last_full_run_at(session: Session, method: str) -> datetime | None:
    """Start of the last finished full cycle of a method (not a follow-up or extra search)."""
    return session.scalar(
        select(m.IngestionRun.started_at)
        .where(
            m.IngestionRun.collection_method == method,
            m.IngestionRun.status != IngestionStatus.RUNNING,
        )
        .order_by(m.IngestionRun.started_at.desc())
        .limit(1)
    )


# A position a bit older than its cycle still belongs to it (FR24 time of the last ADS-B fix).
CYCLE_SLACK = timedelta(minutes=5)


def live_flights(
    session: Session,
    max_age_minutes: int = 45,
    providers: list[str] | None = None,
    airlines: list[str] | None = None,
    since: datetime | None = None,
) -> list[LiveFlight]:
    """Latest position of every airborne flight.

    "Recent" is measured from the newest position in the database, not the wall clock, so the
    map doesn't go empty after the monitor was switched off. Flights on the ground are left out.
    """
    provider_ids = (
        list(session.scalars(select(m.Provider.id).where(m.Provider.code.in_(providers))))
        if providers is not None
        else None
    )
    if provider_ids is not None and not provider_ids:
        return []
    newest_stmt = select(func.max(m.FlightPosition.observed_at))
    if provider_ids is not None:
        newest_stmt = newest_stmt.where(m.FlightPosition.provider_id.in_(provider_ids))
    newest = session.scalar(newest_stmt)
    if newest is None:
        return []
    # since: the last full cycle, so a flight it no longer saw (landed, out of coverage)
    # leaves the map at once instead of staying for max_age_minutes.
    cutoff = since - CYCLE_SLACK if since else newest - timedelta(minutes=max_age_minutes)
    newest_first = func.row_number().over(
        partition_by=m.FlightPosition.flight_id, order_by=m.FlightPosition.observed_at.desc()
    )
    recent = select(m.FlightPosition, newest_first.label("rank")).where(
        m.FlightPosition.observed_at >= cutoff
    )
    if provider_ids is not None:
        recent = recent.where(m.FlightPosition.provider_id.in_(provider_ids))
    ranked = recent.subquery()
    pos = aliased(m.FlightPosition, ranked)
    origin = aliased(m.Airport)
    planned = aliased(m.Airport)
    active = (
        select(m.FlightEvent.flight_id, m.Alert.id.label("alert_id"), m.FlightEvent.state)
        .join(m.Alert, m.Alert.event_id == m.FlightEvent.id)
        .where(m.Alert.status == AlertStatus.ACTIVE)
        .subquery()
    )
    method_by_provider = {
        p.id: METHOD_BY_POSITION_PROVIDER.get(p.code) for p in session.scalars(select(m.Provider))
    }
    rows = session.execute(
        select(m.Flight, pos, origin, planned, active.c.alert_id, active.c.state)
        .join(pos, pos.flight_id == m.Flight.id)
        .join(origin, m.Flight.origin_airport_id == origin.id)
        .outerjoin(planned, m.Flight.planned_destination_airport_id == planned.id)
        .outerjoin(active, active.c.flight_id == m.Flight.id)
        .where(
            ranked.c.rank == 1,
            pos.on_ground.is_not(True),
            m.Flight.airline_code.in_(airlines) if airlines is not None else true(),
        )
        .order_by(m.Flight.airline_code, m.Flight.flight_number)
    )
    rows = rows.all()
    details = _details(session, [r[0].id for r in rows])
    sources = _provider_sources(session)
    return [
        LiveFlight(
            **details.get(flight.id, {}),
            source=sources.get(p.provider_id),
            flight_id=flight.id,
            airline_code=flight.airline_code,
            flight_number=flight.flight_number,
            origin=_airport(o),
            planned_destination=_airport(d),
            position=_position(p),
            alert_id=alert_id,
            alert_state=state.value if state else None,
            collection_method=method_by_provider.get(p.provider_id),
        )
        for flight, p, o, d, alert_id, state in rows
    ]


def flight_track(session: Session, flight_id: uuid.UUID) -> list[PositionOut]:
    positions = session.scalars(
        select(m.FlightPosition)
        .where(m.FlightPosition.flight_id == flight_id)
        .order_by(m.FlightPosition.observed_at)
    ).all()
    return [_position(p) for p in positions]
