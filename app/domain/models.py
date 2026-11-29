"""Modelo canônico: contratos internos independentes de fornecedor.

Adapters de provedores convertem suas respostas para estes tipos; o restante da
aplicação consome apenas este modelo. Todos os horários são ``datetime`` com fuso
(UTC recomendado). Cada registro observado guarda dois instantes: quando o fato
aconteceu na origem (``observed_at``/``*_at``) e quando o sistema o recebeu
(``received_at``).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.domain.enums import (
    ACTIVE_EVENT_STATES,
    AlertStatus,
    ClosureReason,
    ConfidenceBand,
    EventState,
    EventType,
    EvidenceKind,
    IngestionStatus,
    ValueSource,
)


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
"""Horário com fuso obrigatório, sempre convertido para UTC.

Alguns provedores trocam o fuso dos horários para o do aeroporto de diversão; o modelo
canônico normaliza tudo para UTC na entrada.
"""


class CanonicalModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Airport(CanonicalModel):
    icao_code: str = Field(min_length=4, max_length=4)
    iata_code: str | None = Field(default=None, min_length=3, max_length=3)
    name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    timezone: str | None = None

    @field_validator("icao_code", "iata_code", "country_code")
    @classmethod
    def _upper(cls, value: str | None) -> str | None:
        return value.upper() if value else value


class FlightKey(CanonicalModel):
    """Identidade lógica do voo.

    Provisória: o tratamento de codeshare e mudança de identificador ainda é uma
    decisão em aberto. Por ora o voo é identificado pela companhia operadora,
    número, data operacional (no fuso da origem) e aeroporto de origem.
    """

    airline_code: str = Field(min_length=2, max_length=3)
    flight_number: str = Field(min_length=1, max_length=8)
    operational_date: date
    origin_icao: str = Field(min_length=4, max_length=4)


class ExternalFlightRef(CanonicalModel):
    """Identificador do voo em um provedor (ex.: o id do voo no fornecedor)."""

    provider: str
    external_id: str


class FlightPosition(CanonicalModel):
    observed_at: UtcDatetime
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    altitude_ft: int | None = None
    ground_speed_kt: int | None = Field(default=None, ge=0)
    heading_deg: int | None = Field(default=None, ge=0, lt=360)
    vertical_rate_fpm: int | None = None
    on_ground: bool | None = None


class FlightSnapshot(CanonicalModel):
    """Estado do voo como observado por um provedor em um instante.

    Contém apenas valores informados pelo provedor; nada aqui é inferido.
    """

    key: FlightKey
    external_ref: ExternalFlightRef
    observed_at: UtcDatetime
    received_at: UtcDatetime
    planned_destination_icao: str | None = None
    reported_destination_icao: str | None = None
    provider_status_raw: str | None = None
    """Status exatamente como o provedor enviou."""
    provider_reports_diversion: bool | None = None
    scheduled_departure_at: UtcDatetime | None = None
    actual_departure_at: UtcDatetime | None = None
    estimated_arrival_at: UtcDatetime | None = None
    actual_arrival_at: UtcDatetime | None = None
    actual_arrival_icao: str | None = None
    position: FlightPosition | None = None
    callsign: str | None = None
    registration: str | None = None
    """Aircraft registration (e.g. "EC-MLD"), as the provider sends it."""
    aircraft_type: str | None = None
    """ICAO aircraft type code (e.g. "A320")."""
    squawk: str | None = None


class FlightPlan(CanonicalModel):
    """Plano de voo informado pelo provedor, quando disponível (dado opcional).

    Alternados do plano nunca confirmam uma diversão: no máximo viram evidência inferida.
    """

    key: FlightKey
    external_ref: ExternalFlightRef
    observed_at: UtcDatetime
    received_at: UtcDatetime
    route_fixes: tuple[str, ...] = ()
    route_text: str | None = None
    filed_alternates_icao: tuple[str, ...] = ()


class Evidence(CanonicalModel):
    kind: EvidenceKind
    source: ValueSource
    observed_at: UtcDatetime
    description: str
    airport_icao: str | None = None
    details: dict = Field(default_factory=dict)


class FlightEvent(CanonicalModel):
    """Fato operacional detectado (desvio ou retorno à origem) e suas evidências."""

    id: UUID | None = None
    flight_key: FlightKey
    occurrence_seq: int = Field(default=1, ge=1)
    type: EventType
    state: EventState
    planned_destination_icao: str | None = None
    candidate_airport_icao: str | None = None
    candidate_airport_source: ValueSource | None = None
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    actual_landing_icao: str | None = None
    actual_landing_at: UtcDatetime | None = None
    actual_landing_source: ValueSource | None = None
    """``observed`` se o provedor informou o pouso; ``inferred`` se veio da trajetória."""
    detected_at: UtcDatetime
    confirmed_at: UtcDatetime | None = None
    provider_signal_observed_at: UtcDatetime | None = None
    """Primeiro instante (na origem) em que o provedor sinalizou a diversão."""
    provider_signal_received_at: UtcDatetime | None = None
    """Quando o sistema recebeu esse primeiro sinal. Junto com ``detected_at``, mede a
    latência do provedor em relação à inferência por trajetória."""
    closed_at: UtcDatetime | None = None
    closure_reason: ClosureReason | None = None
    evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def _check_consistency(self) -> "FlightEvent":
        if (self.candidate_airport_icao is None) != (self.candidate_airport_source is None):
            raise ValueError("candidate_airport_icao e candidate_airport_source andam juntos")
        if (self.actual_landing_icao is None) != (self.actual_landing_source is None):
            raise ValueError("actual_landing_icao e actual_landing_source andam juntos")
        if self.state == EventState.LANDED and (
            self.actual_landing_icao is None or self.actual_landing_at is None
        ):
            raise ValueError("estado 'landed' exige aeroporto e horário reais do pouso")
        if self.state == EventState.CLOSED and self.closure_reason is None:
            raise ValueError("estado 'closed' exige closure_reason")
        return self

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_EVENT_STATES

    @property
    def candidate_is_confirmed(self) -> bool:
        """Só um aeroporto informado pelo provedor pode ser exibido como confirmado."""
        return self.candidate_airport_source == ValueSource.OBSERVED


class Alert(CanonicalModel):
    """Representação de um evento no painel. Um alerta por evento."""

    id: UUID | None = None
    event_id: UUID
    status: AlertStatus
    opened_at: UtcDatetime
    last_updated_at: UtcDatetime
    closes_at: UtcDatetime | None = None
    closed_at: UtcDatetime | None = None


class IngestionRun(CanonicalModel):
    id: UUID | None = None
    provider: str
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    status: IngestionStatus = IngestionStatus.RUNNING
    flights_requested: int = 0
    snapshots_stored: int = 0
    error_count: int = 0
    error_summary: str | None = None


# --- Regras de ciclo de vida ---------------------------------------------------

ALLOWED_TRANSITIONS: dict[EventState, frozenset[EventState]] = {
    EventState.POSSIBLE: frozenset({EventState.CONFIRMED, EventState.LANDED, EventState.CLOSED}),
    EventState.CONFIRMED: frozenset({EventState.LANDED, EventState.CLOSED}),
    EventState.LANDED: frozenset({EventState.CLOSED}),
    EventState.CLOSED: frozenset(),
}


def can_transition(current: EventState, new: EventState) -> bool:
    """Indica se o evento pode ir de ``current`` para ``new``. Estados nunca regridem."""
    return new in ALLOWED_TRANSITIONS[current]


def alert_closes_at(actual_landing_at: datetime, window_minutes: int) -> datetime:
    """Momento em que o alerta sai da lista ativa.

    Conta a partir do horário REAL do pouso, não de quando o sistema soube do pouso.
    """
    if actual_landing_at.tzinfo is None:
        raise ValueError("actual_landing_at precisa ter fuso horário")
    return actual_landing_at + timedelta(minutes=window_minutes)


def confidence_band(confidence: Decimal | float | None) -> ConfidenceBand | None:
    """Converte a confiança numérica na faixa exibida no painel (D11).

    Limites provisórios: abaixo de 0,6 é baixa; de 0,6 a 0,8 é média; a partir de 0,8, alta.
    """
    if confidence is None:
        return None
    value = float(confidence)
    if value < 0.6:
        return ConfidenceBand.LOW
    if value < 0.8:
        return ConfidenceBand.MEDIUM
    return ConfidenceBand.HIGH
