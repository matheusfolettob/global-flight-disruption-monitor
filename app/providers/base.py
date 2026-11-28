"""Contrato que todo adapter de provedor implementa.

O restante da aplicação conhece apenas esta interface e o modelo canônico
(``app.domain.models``). Um adapter real (ex.: AeroAPI) traduz a resposta do
fornecedor para esses tipos; o simulador gera os mesmos tipos a partir de cenários.
"""

from abc import ABC, abstractmethod
from datetime import datetime

from app.domain.models import Airport, FlightPlan, FlightPosition, FlightSnapshot


class ProviderError(Exception):
    """Falha ao consultar um provedor."""


class ProviderTimeoutError(ProviderError):
    pass


class ProviderRateLimitedError(ProviderError):
    def __init__(self, message: str = "rate limit", retry_after_seconds: float | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ProviderUnavailableError(ProviderError):
    pass


class FlightDataProvider(ABC):
    """Fonte de dados de voo."""

    code: str
    """Identificador estável do provedor (vai para ``providers.code``)."""

    @abstractmethod
    def fetch_snapshots(self, now: datetime) -> list[FlightSnapshot]:
        """Estado atual dos voos monitorados, como o provedor informa em ``now``.

        Pode levantar ``ProviderError``. Snapshots incompletos são permitidos
        (campos ``None``): o provedor nem sempre informa tudo.
        """

    def fetch_track(self, external_id: str, now: datetime) -> list[FlightPosition]:
        """Histórico de posições de um voo até ``now``. Opcional por provedor."""
        raise NotImplementedError(f"{self.code} não oferece histórico de trajetória")

    def fetch_flight_plan(self, external_id: str, now: datetime) -> FlightPlan | None:
        """Plano de voo, se o provedor oferecer. ``None`` quando não houver."""
        return None

    def airports(self) -> list[Airport]:
        """Aeroportos conhecidos pelo adapter (usado para carga inicial). Opcional."""
        return []
