"""FR24 credit meter for /summary: credits spent in the last 24 h, from FR24 /api/usage.

Cached for a few minutes so the dashboard refresh does not call FR24 every time. Every good
reading is also saved in the database (``runtime_settings``), shared with the worker, so a
failed call (e.g. a 429 right after a restart) shows the last known number, never 0.

FR24's number can lag a few minutes behind the calls, so the meter adds what our own
cycles spent since that reading (``ingestion_runs.credits_estimated``): an extra search or
a follow-up shows on the next refresh, not minutes later.
"""

import logging
import time
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.providers.base import ProviderError
from app.repositories import runtime

logger = logging.getLogger(__name__)

CACHE_SECONDS = 120
_cache: dict[str, tuple[float, int | None]] = {}
_read_at: dict[str, datetime] = {}  # period -> when FR24 gave the cached number
_errors: dict[str, str] = {}  # period -> why the last read failed


def fr24_credits_24h(settings: Settings, session: Session | None = None) -> int | None:
    return _credits(settings, "24h", session)


def fr24_credits_month(settings: Settings, session: Session | None = None) -> int | None:
    """Last 30 days: FR24 /api/usage has no billing-month period."""
    return _credits(settings, "30d", session)


def fr24_credits_note(settings: Settings, session: Session | None = None) -> str | None:
    """Why the meter has no fresh number, shown instead of hiding it; None when it has one."""
    if not settings.fr24_api_token:
        return "No FR24_API_TOKEN in .env"
    error = _errors.get("24h")
    if not error:
        return None
    _, at = runtime.fr24_usage(session, "24h") if session is not None else (None, None)
    if at is not None:
        return f"FR24 usage not available right now ({error}); last known at {at:%H:%M} UTC"
    return f"FR24 usage not available: {error}"


def _credits(settings: Settings, period: str, session: Session | None = None) -> int | None:
    value = _remote_credits(settings, period, session)
    if value is None or session is None:
        return value
    at = _read_at.get(period)
    saved, saved_at = runtime.fr24_usage(session, period)
    if saved is not None and saved_at is not None and (at is None or saved_at > at):
        value, at = saved, saved_at  # the worker read FR24 more recently
    if at is None:
        return value
    from app.repositories.queries import credits_since

    return value + credits_since(session, at)


def _remote_credits(settings: Settings, period: str, session: Session | None = None) -> int | None:
    # Read whenever a token is set, whatever the collection method, so the
    # spend stays visible with the simulator or the hybrid method too.
    if not settings.fr24_api_token:
        return None
    cached = _cache.get(period)
    if cached and cached[1] is not None and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    from app.providers.fr24.client import FR24Client

    try:
        value = FR24Client(settings.fr24_api_token.get_secret_value()).credits_used(period)
        _errors.pop(period, None)
        _read_at[period] = datetime.now(UTC)
        if session is not None:
            runtime.save_fr24_usage(session, period, value, _read_at[period])
            session.commit()
    except (ProviderError, Exception) as exc:  # the meter never breaks /summary
        logger.warning("FR24 credit meter failed: %s", exc)
        _errors[period] = str(exc) or type(exc).__name__
        value = cached[1] if cached else None
        if value is None and session is not None:
            value, _ = runtime.fr24_usage(session, period)
        # A failed read is retried on the next refresh, not held for the whole cache time.
        _cache[period] = (time.monotonic() - CACHE_SECONDS + 60, value)
        return value
    _cache[period] = (time.monotonic(), value)
    return value
