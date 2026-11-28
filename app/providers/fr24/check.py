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
        print("FR24_API_TOKEN está vazio no .env.")
        return 1
    sandbox = settings.fr24_env == "sandbox"
    client = FR24Client(token, sandbox=sandbox, sandbox_path=settings.fr24_sandbox_path)
    provider = Flightradar24Provider(client, settings.monitored_airlines.split(","))
    print(f"Ambiente: {settings.fr24_env} ({client.prefix}); companhias: {provider.airlines}")
    try:
        live = client.live_positions(provider.airlines)
        print(f"Posições ao vivo: {len(live)} voos.")
        snapshots = provider.fetch_snapshots(datetime.now(UTC))
    except ProviderError as exc:
        print(f"Falhou: {exc}")
        return 1
    print(f"Voos traduzidos: {len(snapshots)} (chamadas feitas: {client.calls})")
    for s in snapshots[:10]:
        pos = s.position
        print(
            f"- {s.key.airline_code} {s.key.flight_number} {s.key.origin_icao} -> "
            f"{s.planned_destination_icao} (FR24 mostra {s.reported_destination_icao})"
            + (f" em {pos.latitude:.2f},{pos.longitude:.2f} alt {pos.altitude_ft}" if pos else "")
        )
    if live and not snapshots:
        print("Vieram voos, mas nenhum tinha companhia, origem e número. Mande este resultado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
