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


def fr24_credits_24h(settings: Settings) -> int | None:
    return _credits(settings, "24h")


def fr24_credits_month(settings: Settings) -> int | None:
    """Last 30 days: FR24 /api/usage has no billing-month period."""
    return _credits(settings, "30d")


def _credits(settings: Settings, period: str) -> int | None:
    if settings.provider != "flightradar24" or not settings.fr24_api_token:
        return None
    cached = _cache.get(period)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    from app.providers.fr24.client import FR24Client

    try:
        value = FR24Client(settings.fr24_api_token.get_secret_value()).credits_used(period)
    except (ProviderError, Exception) as exc:  # the meter never breaks /summary
        logger.warning("FR24 credit meter failed: %s", exc)
        value = cached[1] if cached else None
    _cache[period] = (time.monotonic(), value)
    return value
