"""Confere a conexão com o Flightradar24 sem gravar nada no banco.

Uso (com o .env preenchido):
    python -m app.providers.fr24.check
    docker compose run --rm worker python -m app.providers.fr24.check

Faz uma chamada de posições ao vivo e os resumos desses voos, e mostra como cada voo foi
traduzido para o sistema. Serve para validar o token de sandbox antes da produção.
"""

from datetime import UTC, datetime

from app.core.config import get_settings
from app.providers.base import ProviderError
from app.providers.fr24.client import FR24Client
from app.providers.fr24.provider import Flightradar24Provider


def main() -> int:
    settings = get_settings()
    token = settings.fr24_api_token.get_secret_value() if settings.fr24_api_token else ""
    if not token:
        print("FR24_API_TOKEN is empty in .env.")
        return 1
    client = FR24Client(token)
    provider = Flightradar24Provider(
        client,
        settings.monitored_airlines.split(","),
        collection=settings.fr24_collection,
        daily_credit_cap=settings.fr24_daily_credit_cap,
        interval_minutes=settings.polling_interval_minutes,
    )
    print(
        f"Token: {settings.fr24_env}; airlines: {provider.airlines}; "
        f"collection: {provider.collection}"
    )
    try:
        snapshots = provider.fetch_snapshots(datetime.now(UTC))
    except ProviderError as exc:
        print(f"Failed: {exc}")
        return 1
    print(f"Credits in the last 24 h before this check: {provider.credits_24h}")
    print(f"This check cost about {client.estimated_credits_24h()} credits.")
    print(f"Flights read: {len(snapshots)} (calls made: {client.calls})")
    for s in snapshots[:10]:
        pos = s.position
        print(
            f"- {s.key.airline_code} {s.key.flight_number} {s.key.origin_icao} -> "
            f"{s.planned_destination_icao} (FR24 shows {s.reported_destination_icao})"
            + (f" at {pos.latitude:.2f},{pos.longitude:.2f} alt {pos.altitude_ft}" if pos else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
