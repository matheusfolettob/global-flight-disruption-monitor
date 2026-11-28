"""Worker: roda o ciclo de alertas a cada ``POLLING_INTERVAL_MINUTES``.

O ciclo (``app.alerts.cycle``) busca os voos no provedor, grava, roda a detecção e grava
eventos e alertas. Todo o estado fica no banco: reiniciar o worker não perde nem duplica nada.
"""

import logging
from datetime import UTC, datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy.orm import sessionmaker

from app.alerts.cycle import CycleResult, CycleSettings, run_cycle
from app.alerts.live_positions import open_event_external_ids, run_opensky_cycle
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.providers.base import FlightDataProvider
from app.providers.registry import build_provider
from app.repositories import runtime
from app.repositories.db import get_engine

logger = logging.getLogger(__name__)


def apply_method(provider: FlightDataProvider, method: str, session) -> None:
    """Tune the FR24 provider for the method picked in the dashboard.

    - fr24: every known flight is read again each cycle (summary light), tracks from FR24.
    - hybrid: positions come from OpenSky every few minutes; FR24 reads again only flights
      with an open event, and no FR24 tracks.
    The FR24 daily credit cap applies in both.
    """
    if not hasattr(provider, "follow"):
        return
    if method == runtime.HYBRID:
        provider.follow = "suspects"
        provider.fetch_tracks = False
        provider.watch = open_event_external_ids(session, provider.code)
    else:
        provider.follow = "all"
        provider.fetch_tracks = True


def run_once(provider: FlightDataProvider, now: datetime | None = None) -> CycleResult | None:
    """Um ciclo com sessão própria. Erro inesperado é registrado e não derruba o worker."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        method = runtime.active_method(session, settings)
        apply_method(provider, method, session)
        return run_cycle(
            session,
            provider,
            now,
            CycleSettings(
                post_landing_window_minutes=settings.post_landing_window_minutes,
                stale_event_timeout_minutes=settings.stale_event_timeout_minutes,
                collection_method=method,
            ),
        )
    except Exception:
        session.rollback()
        logger.exception("Ciclo falhou")
        return None
    finally:
        session.close()


def run_opensky_once(provider: FlightDataProvider, client, now: datetime | None = None) -> None:
    """OpenSky positions for the map, only while the hybrid method is active."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        if runtime.active_method(session, settings) != runtime.HYBRID:
            return
        bbox = tuple(float(x) for x in settings.opensky_bbox.split(","))
        matched = run_opensky_cycle(
            session,
            client,
            getattr(provider, "callsigns", {}),
            [a.strip().upper() for a in settings.monitored_airlines.split(",") if a.strip()],
            bbox,
            settings.opensky_credit_reserve,
            now,
        )
        logger.info("OpenSky: positions for %s flights", matched)
    except Exception:
        session.rollback()
        logger.exception("OpenSky cycle failed")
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
    if settings.provider == "flightradar24" and runtime.opensky_configured(settings):
        from app.providers.opensky.client import OpenSkyClient

        client = OpenSkyClient(
            settings.opensky_client_id, settings.opensky_client_secret.get_secret_value()
        )
        scheduler.add_job(
            run_opensky_once,
            "interval",
            args=[provider, client],
            minutes=settings.opensky_interval_minutes,
            id="opensky-positions",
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
