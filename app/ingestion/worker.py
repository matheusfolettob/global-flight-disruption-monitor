"""Worker de ingestão.

Por enquanto só agenda um ciclo vazio na frequência configurada. A coleta real
(simulador -> normalização -> detecção -> alertas) entra nas próximas etapas.
"""

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.core.config import get_settings
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


def run_cycle() -> None:
    logger.info("Ciclo de ingestão (ainda sem implementação).")


def main() -> None:
    setup_logging()
    settings = get_settings()
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        run_cycle,
        "interval",
        minutes=settings.polling_interval_minutes,
        id="ingestion-cycle",
        max_instances=1,
        coalesce=True,
    )
    logger.info("Worker iniciado; ciclo a cada %s min.", settings.polling_interval_minutes)
    run_cycle()
    scheduler.start()


if __name__ == "__main__":
    main()
