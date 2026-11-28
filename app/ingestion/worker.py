"""Worker de ingestão.

A cada ciclo consulta o provedor ativo e registra o que recebeu. Persistência,
detecção e alertas entram nas próximas etapas do roadmap.
"""

import logging
from datetime import UTC, datetime

from apscheduler.schedulers.blocking import BlockingScheduler

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.providers.base import FlightDataProvider, ProviderError
from app.providers.registry import build_provider

logger = logging.getLogger(__name__)


def run_cycle(provider: FlightDataProvider, now: datetime | None = None) -> int:
    """Executa um ciclo de coleta e devolve quantos snapshots foram recebidos."""
    now = now or datetime.now(UTC)
    try:
        snapshots = provider.fetch_snapshots(now)
    except ProviderError:
        logger.exception("Falha ao consultar o provedor %s", provider.code)
        return 0
    diverted = sum(1 for s in snapshots if s.provider_reports_diversion)
    logger.info(
        "Ciclo de ingestão: provedor=%s snapshots=%d com_sinal_de_diversao=%d",
        provider.code,
        len(snapshots),
        diverted,
    )
    return len(snapshots)


def main() -> None:
    setup_logging()
    settings = get_settings()
    provider = build_provider(settings)
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        run_cycle,
        "interval",
        args=[provider],
        minutes=settings.polling_interval_minutes,
        id="ingestion-cycle",
        max_instances=1,
        coalesce=True,
    )
    logger.info(
        "Worker iniciado; provedor=%s, ciclo a cada %s min.",
        provider.code,
        settings.polling_interval_minutes,
    )
    run_cycle(provider)
    scheduler.start()


if __name__ == "__main__":
    main()
