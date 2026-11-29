"""Escolha do provedor ativo a partir da configuração."""

from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.providers.base import FlightDataProvider
from app.providers.simulator.provider import SimulatorProvider


def build_provider(
    settings: Settings, now: datetime | None = None, kind: str | None = None
) -> FlightDataProvider:
    """``kind`` ("simulator" or "flightradar24") overrides PROVIDER: the dashboard picks it."""
    kind = kind or settings.provider
    if kind == "simulator":
        anchor = settings.simulator_anchor or (now or datetime.now(UTC))
        anchor -= timedelta(minutes=settings.simulator_head_start_minutes)
        return SimulatorProvider(anchor=anchor)
    if kind == "flightradar24":
        from app.providers.fr24.client import FR24Client
        from app.providers.fr24.provider import Flightradar24Provider

        token = settings.fr24_api_token.get_secret_value() if settings.fr24_api_token else ""
        if not token:
            raise ValueError("PROVIDER=flightradar24 precisa de FR24_API_TOKEN no .env")
        client = FR24Client(
            token,
            positions_limit=settings.fr24_max_flights_per_airline,
            results_per_call=settings.fr24_response_limit or 10**9,
        )
        return Flightradar24Provider(
            client,
            settings.monitored_airlines.split(","),
            collection=settings.fr24_collection,
            daily_credit_cap=settings.fr24_daily_credit_cap,
            interval_minutes=settings.fr24_interval_minutes,
            positions_detail=settings.fr24_positions_detail,
        )
    raise ValueError(
        f"Provedor '{settings.provider}' não implementado. Use simulator ou flightradar24."
    )
