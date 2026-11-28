"""Enumerações do modelo canônico.

Os valores são persistidos como texto no banco; renomear um valor exige migração.
"""

from enum import StrEnum


class EventType(StrEnum):
    """Tipo de ocorrência detectada."""

    DIVERSION = "diversion"
    """Voo se dirige (ou pousou) em aeroporto diferente do destino planejado."""

    RETURN_TO_ORIGIN = "return_to_origin"
    """Voo retorna ao aeroporto de origem."""


class EventState(StrEnum):
    """Estados conceituais do evento (Documento 03)."""

    POSSIBLE = "possible"
    """Há evidências, mas não confirmação suficiente."""

    CONFIRMED = "confirmed"
    """Provedor confirmou ou as regras aprovadas determinam confirmação robusta."""

    LANDED = "landed"
    """Pouso identificado; ainda dentro da janela pós-pouso."""

    CLOSED = "closed"
    """Janela pós-pouso encerrada (ou evento descartado); permanece no histórico."""


ACTIVE_EVENT_STATES: frozenset[EventState] = frozenset(
    {EventState.POSSIBLE, EventState.CONFIRMED, EventState.LANDED}
)


class ClosureReason(StrEnum):
    """Por que um evento foi encerrado."""

    POST_LANDING_WINDOW_ELAPSED = "post_landing_window_elapsed"
    """Passaram os minutos configurados após o horário real do pouso."""

    DISMISSED = "dismissed"
    """A hipótese não se sustentou (ex.: voo circulou e retomou o destino original)."""

    NO_LANDING_REPORTED = "no_landing_reported"
    """O provedor nunca informou o pouso; encerrado após o tempo limite sem dados (D16)."""


class AlertStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class ValueSource(StrEnum):
    """Origem de um valor: informado pelo provedor ou inferido pelo sistema.

    Um aeroporto com origem ``INFERRED`` nunca deve ser exibido como destino confirmado.
    """

    OBSERVED = "observed"
    INFERRED = "inferred"


class EvidenceKind(StrEnum):
    """Tipos de evidência que sustentam um evento."""

    PROVIDER_DIVERSION_STATUS = "provider_diversion_status"
    PROVIDER_DESTINATION_CHANGE = "provider_destination_change"
    TRAJECTORY_HEADING = "trajectory_heading"
    APPROACH_TO_AIRPORT = "approach_to_airport"
    HOLDING_PATTERN = "holding_pattern"
    FLIGHT_PLAN_ALTERNATE = "flight_plan_alternate"
    LANDING_REPORTED = "landing_reported"


class IngestionStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class ConfidenceBand(StrEnum):
    """Faixa de confiança exibida no painel (D11)."""

    LOW = "baixa"
    MEDIUM = "media"
    HIGH = "alta"
