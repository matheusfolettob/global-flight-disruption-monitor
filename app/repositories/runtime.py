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


def unavailable_reason(settings: Settings, method: str) -> str | None:
    """Why ``method`` can't be used with this configuration, or None when it can."""
    if settings.provider == "simulator":
        return None if method == SIMULATOR else "The monitor runs with PROVIDER=simulator."
    if method == SIMULATOR:
        return "The monitor runs with real data (PROVIDER=flightradar24)."
    if method == HYBRID and not opensky_configured(settings):
        return "Add OPENSKY_CLIENT_ID and OPENSKY_CLIENT_SECRET to .env and restart."
    return None


def active_method(session: Session, settings: Settings) -> str:
    """The method the next cycle uses: the one picked in the dashboard, if it is usable."""
    if settings.provider == "simulator":
        return SIMULATOR
    chosen = get_value(session, COLLECTION_METHOD) or settings.collection_method
    if chosen not in (FR24, HYBRID) or unavailable_reason(settings, chosen):
        return FR24
    return chosen


def opensky_remaining(session: Session) -> tuple[int | None, datetime | None]:
    value = get_value(session, OPENSKY_REMAINING)
    at = get_value(session, OPENSKY_REMAINING_AT)
    return (
        int(value) if value is not None else None,
        datetime.fromisoformat(at) if at else None,
    )
