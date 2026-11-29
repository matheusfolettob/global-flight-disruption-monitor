"""Ciclo de alertas: busca no provedor, grava, detecta e grava o resultado.

Um ciclo é idempotente: rodar de novo com a mesma resposta do provedor não duplica voo,
snapshot, posição, evento, evidência, histórico nem alerta. Todo o estado fica no banco,
então o worker retoma de onde parou depois de reiniciar.

Por enquanto cada voo tem no máximo uma ocorrência: depois que o evento encerra, o mesmo
voo não abre outro. Uma segunda ocorrência no mesmo voo fica para depois do MVP.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.detection.engine import DEFAULT_CONFIG, evaluate, expire_stale
from app.detection.geo import distance_nm
from app.domain import models as d
from app.domain.enums import AlertStatus, EventState, IngestionStatus
from app.domain.models import alert_closes_at
from app.providers.base import FlightDataProvider, ProviderError
from app.repositories import models as m

logger = logging.getLogger(__name__)


@dataclass
class CycleResult:
    snapshots_received: int = 0
    snapshots_stored: int = 0
    events_changed: int = 0
    events_expired: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class CycleSettings:
    post_landing_window_minutes: int = 30
    stale_event_timeout_minutes: int = 180
    max_tracks_per_cycle: int = 20
    """Provedores em que a trilha custa créditos: no máximo tantas trilhas por ciclo."""
    collection_method: str | None = None
    run_label: str | None = None
    """Stored on the cycle instead of the method, e.g. "fr24-follow-up" for the 1-min cycle."""
    """Method active in this cycle (fr24, hybrid, simulator); stamped on cycle and events."""


class _Airports:
    """Cadastro de aeroportos carregado uma vez por ciclo (ICAO <-> id)."""

    def __init__(self, session: Session):
        rows = session.scalars(select(m.Airport)).all()
        self.id_by_icao = {a.icao_code: a.id for a in rows}
        self.icao_by_id = {a.id: a.icao_code for a in rows}
        self.domain = {
            a.icao_code: d.Airport(
                icao_code=a.icao_code,
                iata_code=a.iata_code,
                name=a.name,
                latitude=a.latitude,
                longitude=a.longitude,
                country_code=a.country_code,
                timezone=a.timezone,
            )
            for a in rows
        }

    def id(self, icao: str | None) -> uuid.UUID | None:
        return self.id_by_icao.get(icao) if icao else None

    def icao(self, airport_id: uuid.UUID | None) -> str | None:
        return self.icao_by_id.get(airport_id) if airport_id else None


def run_cycle(
    session: Session,
    provider: FlightDataProvider,
    now: datetime,
    settings: CycleSettings | None = None,
) -> CycleResult:
    """Executa um ciclo completo e faz commit no final."""
    settings = settings or CycleSettings()
    result = CycleResult()
    provider_id = _ensure_provider(session, provider)
    _ensure_airports(session, provider)
    airports = _Airports(session)

    run = m.IngestionRun(
        provider_id=provider_id,
        started_at=now,
        status=IngestionStatus.RUNNING,
        collection_method=settings.run_label or settings.collection_method,
    )
    session.add(run)
    session.flush()

    spent_before = getattr(provider, "credits_spent_total", None)
    calls_before = getattr(getattr(provider, "client", None), "calls", None)
    try:
        snapshots = provider.fetch_snapshots(now)
    except ProviderError as exc:
        logger.exception("Falha ao consultar o provedor %s", provider.code)
        snapshots = []
        result.errors.append(f"provider: {exc}")
    result.snapshots_received = len(snapshots)
    _store_raw(session, provider, provider_id, run.id, now)
    budget = _TrackBudget(settings.max_tracks_per_cycle)

    for snapshot in snapshots:
        try:
            with session.begin_nested():
                stored, changed = _process_snapshot(
                    session,
                    provider,
                    provider_id,
                    run.id,
                    snapshot,
                    airports,
                    now,
                    settings,
                    budget,
                )
            result.snapshots_stored += stored
            result.events_changed += changed
        except Exception as exc:  # um voo com problema não derruba o ciclo
            logger.exception("Falha ao processar %s", snapshot.external_ref.external_id)
            result.errors.append(f"{snapshot.external_ref.external_id}: {exc}")

    result.events_expired = _expire_stale_events(session, airports, now, settings)

    run.finished_at = now
    if spent_before is not None:
        run.credits_estimated = provider.credits_spent_total - spent_before
    run.flights_requested = result.snapshots_received
    run.snapshots_stored = result.snapshots_stored
    run.error_count = len(result.errors)
    run.error_summary = "\n".join(result.errors)[:2000] or None
    if not result.errors:
        run.status = IngestionStatus.SUCCEEDED
    elif result.snapshots_stored or result.snapshots_received:
        run.status = IngestionStatus.PARTIAL
    else:
        run.status = IngestionStatus.FAILED
    session.commit()
    logger.info(
        "Ciclo: provedor=%s snapshots=%d novos=%d eventos_alterados=%d expirados=%d erros=%d "
        "creditos=%s chamadas=%s",
        provider.code,
        result.snapshots_received,
        result.snapshots_stored,
        result.events_changed,
        result.events_expired,
        len(result.errors),
        run.credits_estimated,
        provider.client.calls - calls_before if calls_before is not None else None,
    )
    return result


# --- Etapas do ciclo ------------------------------------------------------------------


def _ensure_provider(session: Session, provider: FlightDataProvider) -> uuid.UUID:
    session.execute(
        insert(m.Provider)
        .values(id=uuid.uuid4(), code=provider.code, name=provider.code)
        .on_conflict_do_nothing(index_elements=["code"])
    )
    return session.scalar(select(m.Provider.id).where(m.Provider.code == provider.code))


def _ensure_airports(session: Session, provider: FlightDataProvider) -> None:
    """Aeroportos que o próprio adapter conhece (o simulador traz os seus)."""
    for a in provider.airports():
        session.execute(
            insert(m.Airport)
            .values(
                id=uuid.uuid4(),
                icao_code=a.icao_code,
                iata_code=a.iata_code,
                name=a.name,
                latitude=a.latitude,
                longitude=a.longitude,
                country_code=a.country_code,
                timezone=a.timezone,
            )
            .on_conflict_do_nothing(index_elements=["icao_code"])
        )


def _process_snapshot(
    session: Session,
    provider: FlightDataProvider,
    provider_id: uuid.UUID,
    run_id: uuid.UUID,
    snapshot: d.FlightSnapshot,
    airports: _Airports,
    now: datetime,
    settings: CycleSettings,
    budget: "_TrackBudget",
) -> tuple[int, int]:
    flight_id = _upsert_flight(session, provider_id, snapshot, airports)
    stored = _insert_snapshot(session, flight_id, provider_id, run_id, snapshot, airports)

    current_row = _latest_event(session, flight_id)
    if snapshot.position:
        _insert_positions(session, flight_id, provider_id, [snapshot.position], now)
    track = _load_track(session, flight_id)
    if _wants_full_track(provider, snapshot, track, current_row, airports) and budget.take():
        _insert_positions(
            session, flight_id, provider_id, _provider_track(provider, snapshot, now), now
        )
        track = _load_track(session, flight_id)

    current = _to_domain_event(current_row, snapshot.key, airports) if current_row else None
    outcome = evaluate(
        snapshot, track, airports.domain, current, now, settings.post_landing_window_minutes
    )
    if not outcome.changed or outcome.event is None:
        return stored, 0
    _save_event(
        session, flight_id, current_row, outcome.event, outcome.reasons, airports, now, settings
    )
    return stored, 1


class _TrackBudget:
    def __init__(self, limit: int):
        self.left = limit

    def take(self) -> bool:
        if self.left <= 0:
            return False
        self.left -= 1
        return True


def _wants_full_track(
    provider: FlightDataProvider,
    snapshot: d.FlightSnapshot,
    stored: list[d.FlightPosition],
    event: m.FlightEvent | None,
    airports: _Airports,
) -> bool:
    """Pede a trilha completa só quando vale o custo.

    Provedores baratos (o simulador) sempre mandam. Nos que cobram por chamada (FR24), a
    trilha só é pedida se já há evento aberto, ou se entre os dois últimos ciclos o avião se
    afastou do destino planejado longe da origem: é o primeiro indício de diversão.
    """
    if not getattr(provider, "track_on_demand", False):
        return True
    if event is not None and event.state != EventState.CLOSED:
        return True
    planned = airports.domain.get(snapshot.planned_destination_icao or "")
    origin = airports.domain.get(snapshot.key.origin_icao)
    airborne = [p for p in stored if not p.on_ground]
    if planned is None or len(airborne) < 2:
        return False
    before, last = airborne[-2], airborne[-1]
    receding = distance_nm(last.latitude, last.longitude, planned.latitude, planned.longitude) - (
        distance_nm(before.latitude, before.longitude, planned.latitude, planned.longitude)
    )
    away_from_origin = origin is None or (
        distance_nm(last.latitude, last.longitude, origin.latitude, origin.longitude)
        >= DEFAULT_CONFIG.min_distance_from_origin_nm
    )
    return receding >= DEFAULT_CONFIG.min_receding_nm and away_from_origin


def _upsert_flight(
    session: Session, provider_id: uuid.UUID, s: d.FlightSnapshot, airports: _Airports
) -> uuid.UUID:
    origin_id = airports.id(s.key.origin_icao)
    if origin_id is None:
        raise ValueError(f"origin airport {s.key.origin_icao} is not in the airport list")
    session.execute(
        insert(m.Flight)
        .values(
            id=uuid.uuid4(),
            airline_code=s.key.airline_code,
            flight_number=s.key.flight_number,
            operational_date=s.key.operational_date,
            origin_airport_id=origin_id,
            planned_destination_airport_id=airports.id(s.planned_destination_icao),
            scheduled_departure_at=s.scheduled_departure_at,
        )
        .on_conflict_do_nothing(
            index_elements=[
                "airline_code",
                "flight_number",
                "operational_date",
                "origin_airport_id",
            ]
        )
    )
    flight_id = session.scalar(
        select(m.Flight.id).where(
            m.Flight.airline_code == s.key.airline_code,
            m.Flight.flight_number == s.key.flight_number,
            m.Flight.operational_date == s.key.operational_date,
            m.Flight.origin_airport_id == origin_id,
        )
    )
    session.execute(
        insert(m.FlightExternalId)
        .values(
            id=uuid.uuid4(),
            flight_id=flight_id,
            provider_id=provider_id,
            external_id=s.external_ref.external_id,
        )
        .on_conflict_do_nothing(index_elements=["provider_id", "external_id"])
    )
    return flight_id


def _insert_snapshot(
    session: Session,
    flight_id: uuid.UUID,
    provider_id: uuid.UUID,
    run_id: uuid.UUID,
    s: d.FlightSnapshot,
    airports: _Airports,
) -> int:
    res = session.execute(
        insert(m.FlightSnapshot)
        .values(
            id=uuid.uuid4(),
            flight_id=flight_id,
            provider_id=provider_id,
            ingestion_run_id=run_id,
            observed_at=s.observed_at,
            received_at=s.received_at,
            provider_status_raw=s.provider_status_raw,
            provider_reports_diversion=s.provider_reports_diversion,
            planned_destination_airport_id=airports.id(s.planned_destination_icao),
            reported_destination_airport_id=airports.id(s.reported_destination_icao),
            actual_departure_at=s.actual_departure_at,
            estimated_arrival_at=s.estimated_arrival_at,
            actual_arrival_at=s.actual_arrival_at,
            actual_arrival_airport_id=airports.id(s.actual_arrival_icao),
            callsign=s.callsign,
            registration=s.registration,
            aircraft_type=s.aircraft_type,
            squawk=s.squawk,
        )
        .on_conflict_do_nothing(index_elements=["flight_id", "provider_id", "observed_at"])
        .returning(m.FlightSnapshot.id)
    )
    return 1 if res.scalar() is not None else 0


def _provider_track(
    provider: FlightDataProvider, s: d.FlightSnapshot, now: datetime
) -> list[d.FlightPosition]:
    try:
        return provider.fetch_track(s.external_ref.external_id, now)
    except NotImplementedError:
        # Provedor sem histórico: a trilha vai se formando com a posição de cada ciclo.
        return [s.position] if s.position else []


def _insert_positions(
    session: Session,
    flight_id: uuid.UUID,
    provider_id: uuid.UUID,
    positions: list[d.FlightPosition],
    now: datetime,
) -> None:
    if not positions:
        return
    rows = [
        {
            "id": uuid.uuid4(),
            "flight_id": flight_id,
            "provider_id": provider_id,
            "observed_at": p.observed_at,
            "received_at": now,
            "latitude": p.latitude,
            "longitude": p.longitude,
            "altitude_ft": p.altitude_ft,
            "ground_speed_kt": p.ground_speed_kt,
            "heading_deg": p.heading_deg,
            "vertical_rate_fpm": p.vertical_rate_fpm,
            "on_ground": p.on_ground,
        }
        for p in positions
    ]
    session.execute(
        insert(m.FlightPosition)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["flight_id", "provider_id", "observed_at"])
    )


def _load_track(session: Session, flight_id: uuid.UUID) -> list[d.FlightPosition]:
    rows = session.scalars(
        select(m.FlightPosition)
        .where(m.FlightPosition.flight_id == flight_id)
        .order_by(m.FlightPosition.observed_at)
    ).all()
    return [
        d.FlightPosition(
            observed_at=r.observed_at,
            latitude=r.latitude,
            longitude=r.longitude,
            altitude_ft=r.altitude_ft,
            ground_speed_kt=r.ground_speed_kt,
            heading_deg=r.heading_deg,
            vertical_rate_fpm=r.vertical_rate_fpm,
            on_ground=r.on_ground,
        )
        for r in rows
    ]


def _latest_event(session: Session, flight_id: uuid.UUID) -> m.FlightEvent | None:
    return session.scalar(
        select(m.FlightEvent)
        .where(m.FlightEvent.flight_id == flight_id)
        .order_by(m.FlightEvent.occurrence_seq.desc())
        .limit(1)
    )


def _to_domain_event(row: m.FlightEvent, key: d.FlightKey, airports: _Airports) -> d.FlightEvent:
    evidence = tuple(
        d.Evidence(
            kind=e.kind,
            source=e.source,
            observed_at=e.observed_at,
            description=e.description,
            airport_icao=airports.icao(e.airport_id),
            details=e.details or {},
        )
        for e in sorted(row.evidence, key=lambda e: (e.observed_at, e.recorded_at))
    )
    return d.FlightEvent(
        id=row.id,
        flight_key=key,
        occurrence_seq=row.occurrence_seq,
        type=row.type,
        state=row.state,
        planned_destination_icao=airports.icao(row.planned_destination_airport_id),
        candidate_airport_icao=airports.icao(row.candidate_airport_id),
        candidate_airport_source=row.candidate_airport_source,
        confidence=row.confidence,
        actual_landing_icao=airports.icao(row.actual_landing_airport_id),
        actual_landing_at=row.actual_landing_at,
        actual_landing_source=row.actual_landing_source,
        detected_at=row.detected_at,
        confirmed_at=row.confirmed_at,
        provider_signal_observed_at=row.provider_signal_observed_at,
        provider_signal_received_at=row.provider_signal_received_at,
        closed_at=row.closed_at,
        closure_reason=row.closure_reason,
        evidence=evidence,
    )


def _save_event(
    session: Session,
    flight_id: uuid.UUID,
    row: m.FlightEvent | None,
    event: d.FlightEvent,
    reasons: tuple[str, ...],
    airports: _Airports,
    now: datetime,
    settings: CycleSettings,
) -> None:
    before = (
        (row.state, row.candidate_airport_id, row.candidate_airport_source, row.confidence)
        if row
        else None
    )
    known_evidence = (
        {(e.kind, airports.icao(e.airport_id), e.observed_at) for e in row.evidence}
        if row
        else set()
    )
    if row is None:
        row = m.FlightEvent(
            id=uuid.uuid4(),
            flight_id=flight_id,
            occurrence_seq=1,
            collection_method=settings.collection_method,
        )
        session.add(row)

    row.type = event.type
    row.state = event.state
    row.planned_destination_airport_id = airports.id(event.planned_destination_icao)
    row.candidate_airport_id = airports.id(event.candidate_airport_icao)
    row.candidate_airport_source = (
        event.candidate_airport_source if row.candidate_airport_id else None
    )
    row.confidence = event.confidence
    row.actual_landing_airport_id = airports.id(event.actual_landing_icao)
    row.actual_landing_at = event.actual_landing_at
    row.actual_landing_source = (
        event.actual_landing_source if row.actual_landing_airport_id else None
    )
    row.detected_at = event.detected_at
    row.confirmed_at = event.confirmed_at
    row.provider_signal_observed_at = event.provider_signal_observed_at
    row.provider_signal_received_at = event.provider_signal_received_at
    row.closed_at = event.closed_at
    row.closure_reason = event.closure_reason
    session.flush()

    for e in event.evidence:
        if (e.kind, e.airport_icao, e.observed_at) in known_evidence:
            continue
        session.add(
            m.EventEvidence(
                event_id=row.id,
                kind=e.kind,
                source=e.source,
                observed_at=e.observed_at,
                airport_id=airports.id(e.airport_icao),
                description=e.description,
                details=e.details,
            )
        )

    after = (row.state, row.candidate_airport_id, row.candidate_airport_source, row.confidence)
    if after != before:
        session.add(
            m.EventStateChange(
                event_id=row.id,
                changed_at=now,
                from_state=before[0] if before else None,
                to_state=row.state,
                candidate_airport_id=row.candidate_airport_id,
                candidate_airport_source=row.candidate_airport_source,
                confidence=row.confidence,
                reason="; ".join(reasons) or "event updated",
            )
        )
    _sync_alert(session, row, now, settings.post_landing_window_minutes)
    session.flush()


def _sync_alert(session: Session, event: m.FlightEvent, now: datetime, window_minutes: int) -> None:
    """Um alerta por evento: abre junto com o evento e fecha quando ele fecha."""
    alert = session.scalar(select(m.Alert).where(m.Alert.event_id == event.id))
    if alert is None:
        alert = m.Alert(
            event_id=event.id, status=AlertStatus.ACTIVE, opened_at=now, last_updated_at=now
        )
        session.add(alert)
    alert.last_updated_at = now
    if event.actual_landing_at is not None:
        # Conta do horário REAL do pouso, mesmo que a informação chegue atrasada.
        alert.closes_at = alert_closes_at(event.actual_landing_at, window_minutes)
    if event.state == EventState.CLOSED:
        alert.status = AlertStatus.CLOSED
        alert.closed_at = event.closed_at
        if alert.closes_at is None:
            alert.closes_at = event.closed_at


def _expire_stale_events(
    session: Session, airports: _Airports, now: datetime, settings: CycleSettings
) -> int:
    """D16: encerra eventos sem pouso informado depois de muito tempo sem dados do voo."""
    active = session.scalars(
        select(m.FlightEvent).where(m.FlightEvent.state != EventState.CLOSED)
    ).all()
    expired = 0
    for row in active:
        last_data_at = session.scalar(
            select(func.max(m.FlightSnapshot.observed_at)).where(
                m.FlightSnapshot.flight_id == row.flight_id
            )
        )
        if last_data_at is None:
            continue
        flight = session.get(m.Flight, row.flight_id)
        key = d.FlightKey(
            airline_code=flight.airline_code,
            flight_number=flight.flight_number,
            operational_date=flight.operational_date,
            origin_icao=airports.icao(flight.origin_airport_id),
        )
        outcome = expire_stale(
            _to_domain_event(row, key, airports),
            last_data_at,
            now,
            settings.stale_event_timeout_minutes,
        )
        if outcome.changed:
            _save_event(
                session,
                row.flight_id,
                row,
                outcome.event,
                outcome.reasons,
                airports,
                now,
                settings,
            )
            expired += 1
    return expired


RAW_RETENTION = timedelta(days=30)


def _store_raw(
    session: Session, provider: FlightDataProvider, provider_id, run_id, now: datetime
) -> None:
    """Keep the provider's raw answers 30 days for debugging (expired ones are deleted)."""
    drain = getattr(provider, "drain_raw", None)
    if drain is None:
        return
    for answer in drain():
        session.add(
            m.ProviderRawRecord(
                provider_id=provider_id,
                ingestion_run_id=run_id,
                received_at=now,
                payload=answer,
                expires_at=now + RAW_RETENTION,
            )
        )
    session.execute(delete(m.ProviderRawRecord).where(m.ProviderRawRecord.expires_at < now))
