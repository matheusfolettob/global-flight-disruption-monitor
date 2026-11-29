"""Worker: runs the alert cycle of the collection method picked in the dashboard.

O ciclo (``app.alerts.cycle``) busca os voos no provedor, grava, roda a detecção e grava
eventos e alertas. Todo o estado fica no banco: reiniciar o worker não perde nem duplica nada.
"""

import json
import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy.orm import sessionmaker

from app.alerts.cycle import CycleResult, CycleSettings, run_cycle
from app.alerts.live_positions import open_event_external_ids, run_opensky_cycle
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.providers.base import FlightDataProvider
from app.providers.fr24.provider import FIRST_DISCOVERY_WINDOW
from app.providers.registry import build_provider
from app.repositories import runtime
from app.repositories.db import get_engine
from app.repositories.queries import last_full_run_at

logger = logging.getLogger(__name__)


def apply_method(provider: FlightDataProvider, method: str, session) -> None:
    """Tune the FR24 provider for the method picked in the dashboard.

    - fr24 (full search): live positions of every airline flight each cycle (map and
      trajectory detection), and flights with an open event every minute in between.
    - hybrid: positions come from OpenSky every few minutes; FR24 summary light finds each
      flight once and reads again only flights with an open event, and no FR24 tracks.
    The FR24 daily credit cap applies in both.
    """
    if not hasattr(provider, "follow"):
        return
    provider.watch = open_event_external_ids(session, provider.code)
    if method == runtime.HYBRID:
        provider.collection = "summary"
        provider.follow = "suspects"
        provider.fetch_tracks = False
    else:
        provider.collection = "positions"
        provider.follow = "all"
        provider.fetch_tracks = True


TICK_MINUTES = 1


def _seed_fr24_usage(provider: FlightDataProvider, session, now: datetime) -> None:
    """After a restart, start the FR24 cap from the last known total (if under 24 h old)."""
    if not hasattr(provider, "last_reported") or provider.last_reported is not None:
        return
    credits, at = runtime.fr24_usage(session, "24h")
    if credits is not None and at is not None and now - at < timedelta(hours=24):
        provider.last_reported = credits


def _seed_fr24_areas(provider: FlightDataProvider, session) -> None:
    """After a restart, reuse the search areas, so the capped calls are not paid again."""
    client = getattr(provider, "client", None)
    if client is None or not hasattr(client, "areas") or client.areas:
        return
    value = runtime.get_value(session, runtime.FR24_AREAS)
    if value:
        client.areas = json.loads(value)


def _resume_fr24(provider: FlightDataProvider, session, now: datetime) -> None:
    """After a restart, continue FR24 discovery where it stopped (see provider.resume)."""
    if not hasattr(provider, "resume") or provider.last_window_end is not None:
        return
    value = runtime.get_value(session, runtime.FR24_WINDOW_END)
    if not value:
        return
    window_end = datetime.fromisoformat(value)
    if now - window_end > FIRST_DISCOVERY_WINDOW:
        return  # off for too long: the normal 4-hour look-back is needed
    flying = runtime.fr24_flying_ids(session, window_end - timedelta(minutes=30))
    provider.resume(window_end, flying)
    logger.info("FR24 resumed from %s; %s flights still flying", window_end, len(flying))


def _save_airline_status(
    provider: FlightDataProvider, session, searched: list[str], now: datetime
) -> None:
    """Remember when each airline was searched and how many flights it had in the air."""
    if not hasattr(provider, "last_counts") or getattr(provider, "collection", "") != "positions":
        return
    try:
        runtime.save_airline_status(session, searched, provider.last_counts, now)
        session.commit()
    except Exception:  # the cycle's data is already saved; only the counter is lost
        session.rollback()
        logger.exception("Could not save the airline status")


def _save_fr24_usage(provider: FlightDataProvider, session, now: datetime) -> None:
    if getattr(provider, "reported_fresh", False) and provider.last_reported is not None:
        runtime.save_fr24_usage(session, "24h", provider.last_reported, now)
    window_end = getattr(provider, "last_window_end", None)
    if window_end is not None:
        runtime.set_value(session, runtime.FR24_WINDOW_END, window_end.isoformat())
    areas = getattr(getattr(provider, "client", None), "areas", None)
    if areas:
        runtime.set_value(session, runtime.FR24_AREAS, json.dumps(areas))
    session.commit()


class Worker:
    """Runs the cycle of the method picked in the dashboard, at that method's interval.

    The scheduler ticks every minute; a tick runs a cycle only when the active method's
    interval has passed, or right away when the method was just switched. Intervals come from
    the dashboard, else .env (simulator: POLLING_INTERVAL_MINUTES; Flightradar24:
    FR24_INTERVAL_MINUTES). Providers are built on first
    use and kept, so the FR24 flight index survives switching back and forth.
    """

    def __init__(self, settings=None):
        self.settings = settings or get_settings()
        self.providers: dict[str, FlightDataProvider] = {}
        self.last_method: str | None = None
        self.last_cycle_at: datetime | None = None
        self.last_fast_at: datetime | None = None
        # When each airline was last searched by this worker, kept in memory too: if saving
        # the status to the database fails, the extra search must not repeat every minute.
        self.searched_at: dict[str, datetime] = {}

    def provider_for(self, method: str) -> FlightDataProvider:
        kind = "simulator" if method == runtime.SIMULATOR else "flightradar24"
        if kind not in self.providers:
            self.providers[kind] = build_provider(self.settings, kind=kind)
        return self.providers[kind]

    def due(self, method: str, now: datetime, interval: int) -> bool:
        if method != self.last_method or self.last_cycle_at is None:
            return True
        # 30 s of slack so a 1-minute tick that fires slightly early still counts.
        return now - self.last_cycle_at >= timedelta(minutes=interval, seconds=-30)

    def tick(self, now: datetime | None = None) -> CycleResult | None:
        now = now or datetime.now(UTC)
        session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
        method = interval = None
        try:
            method = runtime.active_method(session, self.settings)
            interval = runtime.interval_minutes(session, self.settings, method)
            airlines = runtime.enabled_airlines(session, self.settings)
            if self.last_cycle_at is None:
                self.restore(session, method, interval, airlines, now)
            if not self.due(method, now, interval):
                return self.extra_tick(session, method, now, interval, airlines) or self.fast_tick(
                    session, method, now
                )
            if method != self.last_method:
                logger.info("Collection method: %s", method)
            self.last_method, self.last_cycle_at = method, now
            for icao in airlines:
                self.searched_at[icao] = now
            provider = self.provider_for(method)
            if hasattr(provider, "interval"):
                provider.interval = timedelta(minutes=interval)
            apply_method(provider, method, session)
            if hasattr(provider, "airlines"):
                provider.airlines = airlines
            _seed_fr24_usage(provider, session, now)
            _seed_fr24_areas(provider, session)
            _resume_fr24(provider, session, now)
            result = run_cycle(
                session,
                provider,
                now,
                CycleSettings(
                    post_landing_window_minutes=self.settings.post_landing_window_minutes,
                    stale_event_timeout_minutes=self.settings.stale_event_timeout_minutes,
                    collection_method=method,
                ),
            )
            _save_fr24_usage(provider, session, now)
            _save_airline_status(provider, session, airlines, now)
            return result
        except Exception:
            session.rollback()
            logger.exception("Ciclo falhou")
            return None
        finally:
            if method is not None:
                self.save_schedule(session, method, interval, now)
            session.close()

    def restore(
        self, session, method: str, interval: int, airlines: list[str], now: datetime
    ) -> None:
        """After a stop/start, wait for last cycle + interval instead of calling the provider
        right away, when the last cycle of this method is recent enough.

        Runs at once anyway when an enabled airline has no search within the interval, or a
        flight is in possible/confirmed diversion: its 1-minute follow-up needs the flight
        index that only a full cycle rebuilds."""
        last = last_full_run_at(session, method)
        if last is None or now - last >= timedelta(minutes=interval, seconds=-30):
            return
        if method == runtime.FR24:
            status = runtime.airline_status(session)
            for icao in airlines:
                searched = (status.get(icao) or {}).get("searched_at")
                if not searched or now - datetime.fromisoformat(searched) >= timedelta(
                    minutes=interval
                ):
                    return
            provider = self.provider_for(method)
            if open_event_external_ids(session, provider.code, ["possible", "confirmed"]):
                return
        self.last_method, self.last_cycle_at = method, last
        logger.info(
            "Last %s cycle ran at %s UTC: next one at %s UTC, not now",
            method,
            f"{last:%H:%M}",
            f"{last + timedelta(minutes=interval):%H:%M}",
        )

    def save_schedule(self, session, method: str, interval: int, now: datetime) -> None:
        """When the next full cycle and the next 1-minute follow-up run, for the dashboard's
        countdown (the API runs in another process and cannot read the scheduler)."""
        try:
            if method == self.last_method and self.last_cycle_at is not None:
                next_cycle = self.last_cycle_at + timedelta(minutes=interval)
            else:  # just switched: the next tick runs it
                next_cycle = now + timedelta(minutes=TICK_MINUTES)
            next_follow_up = None
            fast = self.settings.fr24_fast_interval_minutes
            provider = self.providers.get("flightradar24")
            if method == runtime.FR24 and fast > 0 and provider is not None:
                suspects = open_event_external_ids(
                    session, provider.code, ["possible", "confirmed"]
                )
                if suspects:
                    next_follow_up = (self.last_fast_at or now) + timedelta(minutes=fast)
                    next_follow_up = max(next_follow_up, now + timedelta(minutes=TICK_MINUTES))
            runtime.save_schedule(session, next_cycle, next_follow_up)
            session.commit()
        except Exception:  # the countdown never breaks a cycle
            session.rollback()
            logger.exception("Could not save the next cycle time")

    def extra_tick(
        self, session, method: str, now: datetime, interval: int, airlines: list[str]
    ) -> CycleResult | None:
        """An airline just turned on and not searched within the interval: search it now,
        alone, instead of waiting for the next full cycle ("Flightradar24 only")."""
        if method != runtime.FR24 or not airlines:
            return None
        provider = self.providers.get("flightradar24")
        if provider is None or not hasattr(provider, "extra_airlines"):
            return None
        status = runtime.airline_status(session)
        stale = []
        for icao in airlines:
            saved = (status.get(icao) or {}).get("searched_at")
            times = [t for t in (saved and datetime.fromisoformat(saved),
                                 self.searched_at.get(icao)) if t]  # fmt: skip
            if not times or now - max(times) >= timedelta(minutes=interval):
                stale.append(icao)
        if not stale:
            return None
        for icao in stale:  # before the paid call: a failure later never repeats it
            self.searched_at[icao] = now
        logger.info("Extra search for airlines without recent data: %s", ",".join(stale))
        provider.airlines = airlines
        provider.extra_airlines = stale
        try:
            result = run_cycle(
                session,
                provider,
                now,
                CycleSettings(
                    post_landing_window_minutes=self.settings.post_landing_window_minutes,
                    stale_event_timeout_minutes=self.settings.stale_event_timeout_minutes,
                    collection_method=method,
                    run_label=f"{method}-extra",
                ),
            )
        finally:
            provider.extra_airlines = []
        _save_fr24_usage(provider, session, now)
        _save_airline_status(provider, session, stale, now)
        return result

    def fast_tick(self, session, method: str, now: datetime) -> CycleResult | None:
        """Between full cycles, follow flights with an open event every FR24_FAST_INTERVAL."""
        if method != runtime.FR24 or self.settings.fr24_fast_interval_minutes <= 0:
            return None
        if self.last_fast_at and now - self.last_fast_at < timedelta(
            minutes=self.settings.fr24_fast_interval_minutes, seconds=-30
        ):
            return None
        provider = self.providers.get("flightradar24")
        if provider is None or not hasattr(provider, "fast_ids"):
            return None
        # Still in the air: possible or confirmed diversion (a landed one needs no 1-min read).
        suspects = open_event_external_ids(session, provider.code, ["possible", "confirmed"])
        if not suspects:
            return None
        self.last_fast_at = now
        provider.fast_ids = suspects
        try:
            return run_cycle(
                session,
                provider,
                now,
                CycleSettings(
                    post_landing_window_minutes=self.settings.post_landing_window_minutes,
                    stale_event_timeout_minutes=self.settings.stale_event_timeout_minutes,
                    collection_method=method,
                    run_label=f"{method}-follow-up",
                ),
            )
        finally:
            provider.fast_ids = set()

    def opensky_tick(self, client, now: datetime | None = None) -> None:
        provider = self.providers.get("flightradar24")
        if provider is not None:
            run_opensky_once(provider, client, now)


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
            runtime.enabled_airlines(session, settings),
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
    worker = Worker(settings)
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        worker.tick,
        "interval",
        minutes=TICK_MINUTES,
        id="ingestion-cycle",
        max_instances=1,
        coalesce=True,
    )
    if runtime.fr24_configured(settings) and runtime.opensky_configured(settings):
        from app.providers.opensky.client import OpenSkyClient

        client = OpenSkyClient(
            settings.opensky_client_id, settings.opensky_client_secret.get_secret_value()
        )
        scheduler.add_job(
            worker.opensky_tick,
            "interval",
            args=[client],
            minutes=settings.opensky_interval_minutes,
            id="opensky-positions",
            max_instances=1,
            coalesce=True,
        )
    logger.info(
        "Worker started; simulator every %s min, Flightradar24 every %s min; the method "
        "picked in the dashboard decides which runs.",
        settings.polling_interval_minutes,
        settings.fr24_interval_minutes,
    )
    worker.tick()
    scheduler.start()


if __name__ == "__main__":
    main()
