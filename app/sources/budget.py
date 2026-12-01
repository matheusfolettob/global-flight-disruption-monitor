"""Spending limits per source, checked before each paid call.

Each source has one bucket (credits, requests or dollars) that resets every UTC day or every
month. A client asks ``check`` before calling and ``charge`` after the call, and can ``sync``
the bucket with the number the source itself reports (Wingbits /usage, FR24 /usage).

The buckets live in memory; ``app.storage.repo`` saves them after every job and loads them
before the next, so a restart does not forget what was already spent.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.sources.http import QuotaExceeded

Period = Literal["day", "month"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _period_key(period: Period, now: datetime) -> str:
    return now.strftime("%Y-%m-%d" if period == "day" else "%Y-%m")


@dataclass
class Bucket:
    source: str
    unit: str  # "credits", "requests" or "usd"
    nominal: float
    period: Period
    reserve: float = 0
    used: float = 0
    key: str = ""
    overrides: dict[str, float] = field(default_factory=dict)
    """One-off limits for a given day or month key, e.g. {"2026-11-29": 7300}."""

    @property
    def limit(self) -> float:
        return self.overrides.get(self.key, self.nominal)

    @property
    def available(self) -> float:
        return max(self.limit - self.reserve - self.used, 0)


@dataclass
class Budget:
    clock: Callable[[], datetime] = _utcnow
    buckets: dict[str, Bucket] = field(default_factory=dict)

    def add(
        self,
        source: str,
        unit: str,
        limit: float,
        period: Period,
        reserve: float = 0,
        overrides: dict[str, float] | None = None,
    ) -> Bucket:
        bucket = Bucket(source, unit, limit, period, reserve, overrides=dict(overrides or {}))
        bucket.key = _period_key(period, self.clock())
        self.buckets[source] = bucket
        return bucket

    def _bucket(self, source: str) -> Bucket | None:
        bucket = self.buckets.get(source)
        if bucket is None:
            return None
        key = _period_key(bucket.period, self.clock())
        if key != bucket.key:  # new day or month: start again
            bucket.key, bucket.used = key, 0
        return bucket

    def check(self, source: str, cost: float) -> None:
        """Raise QuotaExceeded if ``cost`` does not fit in what is left."""
        bucket = self._bucket(source)
        if bucket is None or cost <= bucket.available:
            return
        raise QuotaExceeded(
            source,
            f"own budget: {cost:g} {bucket.unit} needed, {bucket.available:g} left this "
            f"{bucket.period} (limit {bucket.limit:g}, reserve {bucket.reserve:g})",
        )

    def charge(self, source: str, cost: float) -> None:
        bucket = self._bucket(source)
        if bucket is not None:
            bucket.used += cost

    def sync(self, source: str, used: float) -> None:
        """Trust the source's own count when it is higher than ours."""
        bucket = self._bucket(source)
        if bucket is not None:
            bucket.used = max(bucket.used, used)

    def pace(self, source: str) -> float:
        """For a monthly bucket: 1.0 when spending is on track for the month; above 1 it is
        ahead by that factor (the watch stretches its interval by it)."""
        bucket = self._bucket(source)
        if bucket is None or bucket.period != "month" or not bucket.limit:
            return 1.0
        now = self.clock()
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        nxt = (start + timedelta(days=32)).replace(day=1)
        elapsed = max((now - start) / (nxt - start), 1 / 720)
        return max(1.0, bucket.used / (bucket.limit * elapsed))

    def snapshot(self) -> dict[str, dict]:
        out = {}
        for source in self.buckets:
            b = self._bucket(source)
            out[source] = {
                "unit": b.unit,
                "period": b.period,
                "limit": b.limit,
                "used": round(b.used, 4),
                "available": round(b.available, 4),
            }
        return out
