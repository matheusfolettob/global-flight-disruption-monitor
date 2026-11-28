"""Worker: roda o ciclo de alertas a cada ``POLLING_INTERVAL_MINUTES``.

O ciclo (``app.alerts.cycle``) busca os voos no provedor, grava, roda a detecção e grava
eventos e alertas. Todo o estado fica no banco: reiniciar o worker não perde nem duplica nada.
"""

import logging
from datetime import UTC, datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy.orm import sessionmaker

from app.alerts.cycle import CycleResult, CycleSettings, run_cycle
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.providers.base import FlightDataProvider
from app.providers.registry import build_provider
from app.repositories.db import get_engine

logger = logging.getLogger(__name__)


def run_once(provider: FlightDataProvider, now: datetime | None = None) -> CycleResult | None:
    """Um ciclo com sessão própria. Erro inesperado é registrado e não derruba o worker."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        return run_cycle(
            session,
            provider,
            now,
            CycleSettings(
                post_landing_window_minutes=settings.post_landing_window_minutes,
                stale_event_timeout_minutes=settings.stale_event_timeout_minutes,
            ),
        )
    except Exception:
        session.rollback()
        logger.exception("Ciclo falhou")
        return None
    finally:
        session.close()


def main() -> None:
    setup_logging()
    settings = get_settings()
    provider = build_provider(settings)
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        run_once,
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
    run_once(provider)
    scheduler.start()


if __name__ == "__main__":
    main()
