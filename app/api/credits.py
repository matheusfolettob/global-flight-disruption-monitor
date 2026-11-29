"""FR24 credit meter for /summary: credits spent in the last 24 h, from FR24 /api/usage.

Cached for a few minutes so the dashboard refresh does not call FR24 every time.
"""

import logging
import time

from app.core.config import Settings
from app.providers.base import ProviderError

logger = logging.getLogger(__name__)

CACHE_SECONDS = 300
_cache: dict[str, tuple[float, int | None]] = {}
_errors: dict[str, str] = {}  # period -> why the last read failed


def fr24_credits_24h(settings: Settings) -> int | None:
    return _credits(settings, "24h")


def fr24_credits_month(settings: Settings) -> int | None:
    """Last 30 days: FR24 /api/usage has no billing-month period."""
    return _credits(settings, "30d")


def fr24_credits_note(settings: Settings) -> str | None:
    """Why the meter has no number, shown instead of hiding it; None when it has one."""
    if not settings.fr24_api_token:
        return "No FR24_API_TOKEN in .env"
    error = _errors.get("24h")
    return f"FR24 usage not available: {error}" if error else None


def _credits(settings: Settings, period: str) -> int | None:
    # Read whenever a token is set, whatever the collection method, so the
    # spend stays visible with the simulator or the hybrid method too.
    if not settings.fr24_api_token:
        return None
    cached = _cache.get(period)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    from app.providers.fr24.client import FR24Client

    try:
        value = FR24Client(settings.fr24_api_token.get_secret_value()).credits_used(period)
        _errors.pop(period, None)
    except (ProviderError, Exception) as exc:  # the meter never breaks /summary
        logger.warning("FR24 credit meter failed: %s", exc)
        _errors[period] = str(exc) or type(exc).__name__
        value = cached[1] if cached else None
    _cache[period] = (time.monotonic(), value)
    return value
