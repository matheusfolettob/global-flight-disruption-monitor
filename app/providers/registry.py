"""Escolha do provedor ativo a partir da configuração."""

from datetime import UTC, datetime

from app.core.config import Settings
from app.providers.base import FlightDataProvider
from app.providers.simulator.provider import SimulatorProvider


def build_provider(settings: Settings, now: datetime | None = None) -> FlightDataProvider:
    if settings.provider == "simulator":
        anchor = settings.simulator_anchor or (now or datetime.now(UTC))
        return SimulatorProvider(anchor=anchor)
    if settings.provider == "flightradar24":
        from app.providers.fr24.client import FR24Client
        from app.providers.fr24.provider import Flightradar24Provider

        token = settings.fr24_api_token.get_secret_value() if settings.fr24_api_token else ""
        if not token:
            raise ValueError("PROVIDER=flightradar24 precisa de FR24_API_TOKEN no .env")
        client = FR24Client(
            token,
            sandbox=settings.fr24_env == "sandbox",
            sandbox_path=settings.fr24_sandbox_path,
        )
        return Flightradar24Provider(client, settings.monitored_airlines.split(","))
    raise ValueError(
        f"Provedor '{settings.provider}' não implementado. Use simulator ou flightradar24."
    )
