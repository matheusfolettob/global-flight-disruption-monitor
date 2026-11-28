"""Escolha do provedor ativo a partir da configuração."""

from datetime import UTC, datetime

from app.core.config import Settings
from app.providers.base import FlightDataProvider
from app.providers.simulator.provider import SimulatorProvider


def build_provider(settings: Settings, now: datetime | None = None) -> FlightDataProvider:
    if settings.provider == "simulator":
        anchor = settings.simulator_anchor or (now or datetime.now(UTC))
        return SimulatorProvider(anchor=anchor)
    raise ValueError(
        f"Provedor '{settings.provider}' não implementado. Use PROVIDER=simulator por enquanto."
    )
