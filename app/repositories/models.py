"""Tabelas do PostgreSQL (Documento 05 — docs/05-database-design.md).

Princípios aplicados:
- timestamps da origem (``observed_at``) e do processamento (``received_at``/``recorded_at``);
- valores observados (snapshots) separados de valores inferidos (eventos e evidências);
- histórico append-only: snapshots, posições, evidências e mudanças de estado não são sobrescritos;
- idempotência garantida por constraints únicas, não só pela aplicação.
"""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import (
    AlertStatus,
    ClosureReason,
    EventState,
    EventType,
    EvidenceKind,
    IngestionStatus,
    ValueSource,
)
from app.repositories.db import Base


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    """Enum guardado como texto com CHECK (sem tipo nativo, mais fácil de evoluir).

    ``name`` vira o nome do CHECK; precisa ser único dentro de cada tabela.
    """
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=40,
        values_callable=lambda e: [m.value for m in e],
    )


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _ts(nullable: bool = False, **kwargs: Any) -> Any:
    return mapped_column(DateTime(timezone=True), nullable=nullable, **kwargs)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _airport_fk(nullable: bool = True) -> Any:
    return mapped_column(ForeignKey("airports.id"), nullable=nullable)


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[uuid.UUID] = _pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()


class RuntimeSetting(Base):
    """Settings changed from the dashboard while running (e.g. the collection method)."""

    __tablename__ = "runtime_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    # Text: the airline list and per-airline status grow with every airline added.
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = _ts(server_default=func.now(), onupdate=func.now())


class Airport(Base):
    __tablename__ = "airports"

    id: Mapped[uuid.UUID] = _pk()
    icao_code: Mapped[str] = mapped_column(String(4), unique=True)
    iata_code: Mapped[str | None] = mapped_column(String(3), index=True)
    name: Mapped[str] = mapped_column(String(200))
    latitude: Mapped[float]
    longitude: Mapped[float]
    country_code: Mapped[str | None] = mapped_column(String(2))
    timezone: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
    )


class Flight(Base):
    """Identidade interna do voo. Chave lógica provisória (ver decisão sobre codeshare)."""

    __tablename__ = "flights"

    id: Mapped[uuid.UUID] = _pk()
    airline_code: Mapped[str] = mapped_column(String(3))
    flight_number: Mapped[str] = mapped_column(String(8))
    operational_date: Mapped[date] = mapped_column(Date)
    origin_airport_id: Mapped[uuid.UUID] = _airport_fk(nullable=False)
    planned_destination_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    scheduled_departure_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _ts(server_default=func.now(), onupdate=func.now())

    external_ids: Mapped[list["FlightExternalId"]] = relationship(back_populates="flight")
    events: Mapped[list["FlightEvent"]] = relationship(back_populates="flight")

    __table_args__ = (
        UniqueConstraint("airline_code", "flight_number", "operational_date", "origin_airport_id"),
        Index("ix_flights_operational_date", "operational_date"),
    )


class FlightExternalId(Base):
    """Identificadores do voo em cada provedor (um voo pode ter vários ao longo do tempo)."""

    __tablename__ = "flight_external_ids"

    id: Mapped[uuid.UUID] = _pk()
    flight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    external_id: Mapped[str] = mapped_column(String(120))
    first_seen_at: Mapped[datetime] = _created_at()

    flight: Mapped[Flight] = relationship(back_populates="external_ids")

    __table_args__ = (UniqueConstraint("provider_id", "external_id"),)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[uuid.UUID] = _pk()
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    started_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts(nullable=True)
    status: Mapped[IngestionStatus] = mapped_column(_enum(IngestionStatus, "ingestion_status"))
    flights_requested: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    snapshots_stored: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_summary: Mapped[str | None] = mapped_column(Text)
    # Collection method active in this cycle ("fr24", "hybrid", "simulator"): comparison base.
    collection_method: Mapped[str | None] = mapped_column(String(20))
    # Estimated provider credits of this cycle: the sum of every call it made (FR24 table).
    credits_estimated: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (Index("ix_ingestion_runs_started_at", "started_at"),)


class ProviderRawRecord(Base):
    """Payload original, apenas se permitido por contrato. ``expires_at`` aplica a retenção."""

    __tablename__ = "provider_raw_records"

    id: Mapped[uuid.UUID] = _pk()
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    received_at: Mapped[datetime] = _ts()
    payload: Mapped[dict | None] = mapped_column(JSONB)
    storage_uri: Mapped[str | None] = mapped_column(String(500))
    expires_at: Mapped[datetime | None] = _ts(nullable=True, index=True)

    __table_args__ = (
        CheckConstraint(
            "payload IS NOT NULL OR storage_uri IS NOT NULL", name="payload_or_storage_uri"
        ),
    )


class FlightSnapshot(Base):
    """Estado observado de um voo num instante, como informado pelo provedor (nada inferido)."""

    __tablename__ = "flight_snapshots"

    id: Mapped[uuid.UUID] = _pk()
    flight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    raw_record_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("provider_raw_records.id", ondelete="SET NULL")
    )
    observed_at: Mapped[datetime] = _ts()
    received_at: Mapped[datetime] = _ts()
    provider_status_raw: Mapped[str | None] = mapped_column(String(120))
    provider_reports_diversion: Mapped[bool | None]
    planned_destination_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    reported_destination_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    actual_departure_at: Mapped[datetime | None] = _ts(nullable=True)
    estimated_arrival_at: Mapped[datetime | None] = _ts(nullable=True)
    actual_arrival_at: Mapped[datetime | None] = _ts(nullable=True)
    actual_arrival_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    callsign: Mapped[str | None] = mapped_column(String(12))
    registration: Mapped[str | None] = mapped_column(String(12))
    aircraft_type: Mapped[str | None] = mapped_column(String(8))
    squawk: Mapped[str | None] = mapped_column(String(4))

    __table_args__ = (
        # Reprocessar a mesma resposta não duplica o snapshot.
        UniqueConstraint("flight_id", "provider_id", "observed_at"),
    )


class FlightPlan(Base):
    """Plano de voo/rota arquivada informado pelo provedor (opcional, append-only).

    ``filed_alternates_icao`` guarda alternados só se o provedor os enviar; nunca confirmam
    uma diversão.
    """

    __tablename__ = "flight_plans"

    id: Mapped[uuid.UUID] = _pk()
    flight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    observed_at: Mapped[datetime] = _ts()
    received_at: Mapped[datetime] = _ts()
    route_fixes: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    route_text: Mapped[str | None] = mapped_column(Text)
    filed_alternates_icao: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (UniqueConstraint("flight_id", "provider_id", "observed_at"),)


class FlightPosition(Base):
    __tablename__ = "flight_positions"

    id: Mapped[uuid.UUID] = _pk()
    flight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("providers.id"))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("flight_snapshots.id", ondelete="SET NULL")
    )
    observed_at: Mapped[datetime] = _ts()
    received_at: Mapped[datetime] = _ts()
    latitude: Mapped[float]
    longitude: Mapped[float]
    altitude_ft: Mapped[int | None]
    ground_speed_kt: Mapped[int | None]
    heading_deg: Mapped[int | None]
    vertical_rate_fpm: Mapped[int | None]
    on_ground: Mapped[bool | None]

    __table_args__ = (
        UniqueConstraint("flight_id", "provider_id", "observed_at"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        CheckConstraint("heading_deg IS NULL OR heading_deg BETWEEN 0 AND 359", name="heading"),
    )


class FlightEvent(Base):
    """Ocorrência de desvio/retorno à origem. Chave de ocorrência: (flight_id, occurrence_seq)."""

    __tablename__ = "flight_events"

    id: Mapped[uuid.UUID] = _pk()
    flight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    occurrence_seq: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    type: Mapped[EventType] = mapped_column(_enum(EventType, "event_type"))
    state: Mapped[EventState] = mapped_column(_enum(EventState, "event_state"))
    planned_destination_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    candidate_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    candidate_airport_source: Mapped[ValueSource | None] = mapped_column(
        _enum(ValueSource, "value_source")
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    actual_landing_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    actual_landing_at: Mapped[datetime | None] = _ts(nullable=True)
    actual_landing_source: Mapped[ValueSource | None] = mapped_column(
        _enum(ValueSource, "actual_landing_source")
    )
    detected_at: Mapped[datetime] = _ts()
    confirmed_at: Mapped[datetime | None] = _ts(nullable=True)
    # Primeiro sinal explícito do provedor: mede quanto ele demora em relação à inferência.
    provider_signal_observed_at: Mapped[datetime | None] = _ts(nullable=True)
    provider_signal_received_at: Mapped[datetime | None] = _ts(nullable=True)
    closed_at: Mapped[datetime | None] = _ts(nullable=True)
    closure_reason: Mapped[ClosureReason | None] = mapped_column(
        _enum(ClosureReason, "closure_reason")
    )
    # Collection method active when the event was detected (comparison base between methods).
    collection_method: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _ts(server_default=func.now(), onupdate=func.now())

    flight: Mapped[Flight] = relationship(back_populates="events")
    evidence: Mapped[list["EventEvidence"]] = relationship(back_populates="event")
    state_changes: Mapped[list["EventStateChange"]] = relationship(back_populates="event")
    alert: Mapped["Alert | None"] = relationship(back_populates="event")

    __table_args__ = (
        UniqueConstraint("flight_id", "occurrence_seq"),
        # No máximo uma ocorrência ativa por voo: reinícios e reprocessamentos
        # não conseguem abrir um segundo evento para o mesmo desvio.
        Index(
            "uq_flight_events_one_active_per_flight",
            "flight_id",
            unique=True,
            postgresql_where=text("state <> 'closed'"),
        ),
        Index("ix_flight_events_state_detected_at", "state", "detected_at"),
        CheckConstraint("occurrence_seq >= 1", name="occurrence_seq_positive"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        CheckConstraint(
            "(candidate_airport_id IS NULL) = (candidate_airport_source IS NULL)",
            name="candidate_airport_has_source",
        ),
        CheckConstraint(
            "(actual_landing_airport_id IS NULL) = (actual_landing_source IS NULL)",
            name="landing_airport_has_source",
        ),
        CheckConstraint(
            "state <> 'landed' OR "
            "(actual_landing_airport_id IS NOT NULL AND actual_landing_at IS NOT NULL)",
            name="landed_requires_landing",
        ),
        CheckConstraint(
            "state <> 'closed' OR (closed_at IS NOT NULL AND closure_reason IS NOT NULL)",
            name="closed_requires_reason",
        ),
    )


class EventEvidence(Base):
    """Evidência que sustenta (ou motivou a mudança de) um evento. Append-only."""

    __tablename__ = "event_evidence"

    id: Mapped[uuid.UUID] = _pk()
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("flight_events.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[EvidenceKind] = mapped_column(_enum(EvidenceKind, "evidence_kind"))
    source: Mapped[ValueSource] = mapped_column(_enum(ValueSource, "value_source"))
    observed_at: Mapped[datetime] = _ts()
    recorded_at: Mapped[datetime] = _created_at()
    airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("flight_snapshots.id", ondelete="SET NULL")
    )
    description: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))

    event: Mapped[FlightEvent] = relationship(back_populates="evidence")


class EventStateChange(Base):
    """Histórico de alterações do evento: estado, aeroporto candidato e confiança."""

    __tablename__ = "event_state_changes"

    id: Mapped[uuid.UUID] = _pk()
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flight_events.id", ondelete="CASCADE"))
    changed_at: Mapped[datetime] = _ts()
    from_state: Mapped[EventState | None] = mapped_column(_enum(EventState, "from_state"))
    to_state: Mapped[EventState] = mapped_column(_enum(EventState, "to_state"))
    candidate_airport_id: Mapped[uuid.UUID | None] = _airport_fk()
    candidate_airport_source: Mapped[ValueSource | None] = mapped_column(
        _enum(ValueSource, "value_source")
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    reason: Mapped[str] = mapped_column(Text)

    event: Mapped[FlightEvent] = relationship(back_populates="state_changes")

    __table_args__ = (
        Index("ix_event_state_changes_event_id_changed_at", "event_id", "changed_at"),
    )


class Alert(Base):
    """Representação do evento no painel. Exatamente um alerta por evento."""

    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = _pk()
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("flight_events.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[AlertStatus] = mapped_column(_enum(AlertStatus, "alert_status"))
    opened_at: Mapped[datetime] = _ts()
    last_updated_at: Mapped[datetime] = _ts()
    closes_at: Mapped[datetime | None] = _ts(nullable=True)
    closed_at: Mapped[datetime | None] = _ts(nullable=True)

    event: Mapped[FlightEvent] = relationship(back_populates="alert")

    __table_args__ = (
        Index("ix_alerts_status_closes_at", "status", "closes_at"),
        CheckConstraint("status <> 'closed' OR closed_at IS NOT NULL", name="closed_has_closed_at"),
    )
