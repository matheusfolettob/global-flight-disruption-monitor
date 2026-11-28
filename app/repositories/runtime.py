"""Settings changed from the dashboard while the monitor runs, kept in ``runtime_settings``.

The API writes them; the worker reads them at the start of every cycle, so a change takes
effect on the next cycle without editing .env or restarting.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.repositories import models as m

COLLECTION_METHOD = "collection_method"
OPENSKY_REMAINING = "opensky_remaining"
OPENSKY_REMAINING_AT = "opensky_remaining_at"

INTERVAL_PREFIX = "interval_minutes:"
MIN_INTERVAL = 1
MAX_INTERVAL = 120
# Rough number of Vueling flights in the air at once, for the credit estimate.
TYPICAL_FLIGHTS_IN_AIR = 100

FR24 = "fr24"
HYBRID = "hybrid"
SIMULATOR = "simulator"


def get_value(session: Session, key: str) -> str | None:
    return session.scalar(select(m.RuntimeSetting.value).where(m.RuntimeSetting.key == key))


def set_value(session: Session, key: str, value: str) -> None:
    now = datetime.now(UTC)
    session.execute(
        insert(m.RuntimeSetting)
        .values(key=key, value=value, updated_at=now)
        .on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_at": now})
    )


def opensky_configured(settings: Settings) -> bool:
    return bool(settings.opensky_client_id and settings.opensky_client_secret)


def fr24_configured(settings: Settings) -> bool:
    return bool(settings.fr24_api_token and settings.fr24_api_token.get_secret_value())


def unavailable_reason(settings: Settings, method: str) -> str | None:
    """Why ``method`` can't be used with the keys in .env, or None when it can."""
    if method == SIMULATOR:
        return None
    if not fr24_configured(settings):
        return "Add FR24_API_TOKEN to .env and restart."
    if method == HYBRID and not opensky_configured(settings):
        return "Add OPENSKY_CLIENT_ID and OPENSKY_CLIENT_SECRET to .env and restart."
    return None


def default_method(settings: Settings) -> str:
    """Method used until one is picked in the dashboard: PROVIDER and COLLECTION_METHOD."""
    if settings.provider == "simulator":
        return SIMULATOR
    return settings.collection_method


def active_method(session: Session, settings: Settings) -> str:
    """The method the next cycle uses: the one picked in the dashboard, if its keys exist.

    PROVIDER in .env is only the starting point; the dashboard choice wins.
    """
    for method in (get_value(session, COLLECTION_METHOD), default_method(settings), FR24):
        if method in (SIMULATOR, FR24, HYBRID) and not unavailable_reason(settings, method):
            return method
    return SIMULATOR


def opensky_remaining(session: Session) -> tuple[int | None, datetime | None]:
    value = get_value(session, OPENSKY_REMAINING)
    at = get_value(session, OPENSKY_REMAINING_AT)
    return (
        int(value) if value is not None else None,
        datetime.fromisoformat(at) if at else None,
    )


def interval_group(method: str) -> str:
    """Both Flightradar24 methods share one interval; the simulator has its own."""
    return SIMULATOR if method == SIMULATOR else FR24


def default_interval(settings: Settings, method: str) -> int:
    if interval_group(method) == SIMULATOR:
        return settings.polling_interval_minutes
    return settings.fr24_interval_minutes


def interval_minutes(session: Session, settings: Settings, method: str) -> int:
    """Cycle interval of ``method``: set in the dashboard, else from .env."""
    value = get_value(session, INTERVAL_PREFIX + interval_group(method))
    if value and value.isdigit() and MIN_INTERVAL <= int(value) <= MAX_INTERVAL:
        return int(value)
    return default_interval(settings, method)


def set_interval(session: Session, method: str, minutes: int) -> None:
    set_value(session, INTERVAL_PREFIX + interval_group(method), str(minutes))


def fr24_credits_per_day(interval: int) -> int:
    """Estimate for the fr24 method: about 1 credit per flight in the air per cycle."""
    return TYPICAL_FLIGHTS_IN_AIR * (24 * 60 // interval)
