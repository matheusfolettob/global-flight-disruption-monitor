"""Cliente HTTP mínimo da API do Flightradar24 (plano Explorer).

Caminhos, cabeçalhos e campos seguem o SDK oficial em Python (``fr24sdk`` 0.3.1):
- ``GET /api/live/flight-positions/full``: voos no ar agora (filtro ``operating_as``);
- ``GET /api/flight-summary/full``: decolagem, pouso e destino real (``flight_ids``);
- ``GET /api/flight-tracks``: trilha completa de um voo (``flight_id``).

O token de sandbox usa os mesmos caminhos (``/api/...``) e devolve dados fixos, sem custo:
o que muda é só o token. Validado no Mac do Matheus em 28/11/2026.
"""

import logging
import time
from collections import deque
from datetime import UTC, datetime, timedelta

import httpx

from app.providers.base import (
    ProviderError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://fr24api.flightradar24.com"
MAX_IDS_PER_CALL = 15  # limite do SDK para listas em query string
# FR24 allows 10 requests per minute (Explorer): the client waits rather than get a 429.
MAX_CALLS_PER_MINUTE = 10
MAX_POSITIONS_LIMIT = 30000  # FR24 docs: "limit: Limit of results. Max 30000."
# "Response limit" of the FR24 plan (pricing page): Explorer 20 flights per answer, Essential
# 300, Advanced unlimited, whatever ``limit`` says (seen on 2026-11-29: AZU 20, ETD 20, SVA 20
# with flights left out). A full answer means "maybe more": the area is split in four and
# searched again (see live_positions). FR24_RESPONSE_LIMIT sets it.
RESULTS_PER_CALL = 20
MAX_SPLIT_DEPTH = 6  # world / 4^6: areas of about 2.8° x 5.6°

# Credits per returned flight (FR24 credit table, Explorer plan). An empty answer costs 1.
CREDITS_PER_ROW = {
    "/live/flight-positions/full": 8,
    "/live/flight-positions/light": 6,
    "/flight-summary/full": 2,
    "/flight-summary/light": 1,
    "/flight-tracks": 40,
    "/usage": 0,
}
# Flight summary rows of flights that already ended (historical, up to 30 days old).
HISTORICAL_CREDITS_PER_ROW = {
    "/flight-summary/full": 3,
    "/flight-summary/light": 2,
}


class FR24Client:
    def __init__(
        self,
        token: str,
        base_url: str = BASE_URL,
        timeout: float = 30,
        http: httpx.Client | None = None,
        positions_limit: int = MAX_POSITIONS_LIMIT,
        results_per_call: int = RESULTS_PER_CALL,
    ):
        self.results_per_call = results_per_call
        # Areas that answered below the cap last cycle, per airline (quadtree keys: "" is the
        # world, each digit a quarter 0 NW, 1 NE, 2 SW, 3 SE). Reused so the next cycle does
        # not pay the capped calls again.
        self.areas: dict[str, list[str]] = {}
        # Every answer, for provider_raw_records (debugging, kept 30 days).
        self.raw_log: list[dict] = []
        # FR24 returns only 20 flights when no limit is sent.
        self.positions_limit = max(1, min(positions_limit, MAX_POSITIONS_LIMIT))
        self.prefix = "/api"
        self._http = http or httpx.Client(base_url=base_url, timeout=timeout)
        self._headers = {
            "Accept": "application/json",
            "Accept-Version": "v1",
            "Authorization": f"Bearer {token}",
        }
        self.calls = 0
        self._call_times: deque[float] = deque()
        self.sleep = time.sleep  # replaced in tests
        self.clock = time.monotonic
        """Chamadas feitas desde o início do processo (para acompanhar o gasto de créditos)."""
        self._spent: deque[tuple[datetime, int]] = deque()
        self.last_cost = 0
        self.total_spent = 0
        """Estimated credits since the process started (the cycle stores its share)."""
        """Estimated credits per call, to enforce the daily cap even if /usage lags."""

    def _charge(self, path: str, rows: list[dict]) -> None:
        """Local estimate of what FR24 bills, per its credit table.

        Flight summary bills a flight as live only while ``flight_ended`` is false; an ended
        flight (up to 30 days old) is historical and costs more. An empty response costs 1.
        """
        per_row = CREDITS_PER_ROW.get(path, 1)
        if not per_row:
            return
        if not rows:
            cost = 1
        elif path in HISTORICAL_CREDITS_PER_ROW:
            ended = sum(1 for r in rows if r.get("flight_ended"))
            cost = per_row * (len(rows) - ended) + HISTORICAL_CREDITS_PER_ROW[path] * ended
        else:
            cost = per_row * len(rows)
        self._spent.append((datetime.now(UTC), cost))
        self.last_cost = cost
        self.total_spent += cost

    def estimated_credits_24h(self) -> int:
        """Credits this process estimates it spent in the last 24 h."""
        cutoff = datetime.now(UTC) - timedelta(hours=24)
        while self._spent and self._spent[0][0] < cutoff:
            self._spent.popleft()
        return sum(c for _, c in self._spent)

    def credits_used_24h(self) -> int:
        """Credits spent in the last 24 h according to FR24 (/api/usage)."""
        return self.credits_used("24h")

    def credits_used(self, period: str) -> int:
        """Credits spent in the period (24h, 7d, 30d, 1y) according to FR24 (/api/usage)."""
        return sum(int(r.get("credits", 0)) for r in self.usage(period))

    def _get(self, path: str, params: dict) -> list[dict]:
        url = f"{self.prefix}{path}"
        self._throttle()
        self.calls += 1
        try:
            response = self._http.get(url, params=params, headers=self._headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"FR24 {url}: tempo esgotado") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"FR24 {url}: {exc}") from exc
        status = response.status_code
        if status == 429:
            retry = response.headers.get("Retry-After")
            raise ProviderRateLimitedError(
                "FR24: limite de chamadas", float(retry) if retry and retry.isdigit() else None
            )
        if status in (401, 403):
            raise ProviderError(f"FR24 {url}: token recusado ({status}); confira FR24_API_TOKEN")
        if status == 402:
            raise ProviderError("FR24: créditos do plano esgotados (402)")
        if status >= 500:
            raise ProviderUnavailableError(f"FR24 {url}: erro {status}")
        if status >= 400:
            raise ProviderError(f"FR24 {url}: erro {status}: {response.text[:300]}")
        body = response.json()
        rows = body.get("data") or [] if isinstance(body, dict) else []
        self._charge(path, rows)
        self.raw_log.append(
            {"path": path, "params": params, "at": datetime.now(UTC).isoformat(), "data": rows}
        )
        return rows

    def _throttle(self) -> None:
        """Keep under FR24's per-minute request limit: wait when the last minute is full."""
        now = self.clock()
        while self._call_times and now - self._call_times[0] >= 60:
            self._call_times.popleft()
        if len(self._call_times) >= MAX_CALLS_PER_MINUTE:
            self.sleep(60 - (now - self._call_times[0]) + 0.5)
            now = self.clock()
            self._call_times.popleft()
        self._call_times.append(now)

    def live_positions(self, operating_as: list[str], detail: str = "full") -> list[dict]:
        """One call per airline: with several airlines in one call, FR24 returned only part
        of the flights. Same credits: FR24 charges per flight.

        ``limit`` is always sent: without it FR24 returns 20 flights at most.
        ``detail`` "light" (6 credits per flight) has no airline field: each row is tagged with
        the airline asked for, which the operating_as filter guarantees (also done when the
        full answer leaves operating_as empty).

        The Explorer plan answers at most ``results_per_call`` flights per call, whatever the
        limit: a full answer may be cut, so that area is split in four and each quarter
        searched again, down to MAX_SPLIT_DEPTH. The areas that answered below the cap are
        reused next cycle (four sibling areas with few flights merge back), so a capped call
        is paid once, not every cycle. Each flight is returned once (by fr24_id)."""
        rows: list[dict] = []
        for airline in operating_as:
            rows.extend(self._airline_positions(airline, detail))
        return rows

    def _airline_positions(self, airline: str, detail: str = "full") -> list[dict]:
        found: dict[str, dict] = {}
        counts: dict[str, int] = {}
        # First time: the world in four quarters (a world call would be capped anyway).
        queue = list(self.areas.get(airline) or ["0", "1", "2", "3"])
        while queue:
            key = queue.pop(0)
            params = {"operating_as": airline, "limit": self.positions_limit}
            if key:
                params["bounds"] = _bounds(key)
            answer = self._get(f"/live/flight-positions/{detail}", params)
            for row in answer:
                # The filter guarantees the airline even when FR24 leaves operating_as empty.
                if not row.get("operating_as"):
                    row["operating_as"] = airline
                if row.get("fr24_id"):
                    found[row["fr24_id"]] = row
            if len(answer) >= self.results_per_call and len(key) < MAX_SPLIT_DEPTH:
                logger.info(
                    "FR24 %s: %s flights in area '%s' (cap): splitting it",
                    airline, len(answer), key or "world",
                )  # fmt: skip
                queue += [key + q for q in "0123"]
                continue
            if len(answer) >= self.results_per_call:
                logger.warning("FR24 %s: area '%s' still capped at the smallest size", airline, key)
            counts[key] = len(answer)
        self.areas[airline] = _merge_quiet_areas(counts, self.results_per_call)
        return list(found.values())

    def _batched(self, path: str, name: str, values: list[str]) -> list[dict]:
        rows: list[dict] = []
        for i in range(0, len(values), MAX_IDS_PER_CALL):
            rows.extend(self._get(path, {name: ",".join(values[i : i + MAX_IDS_PER_CALL])}))
        return rows

    def live_positions_light(self, callsigns: list[str]) -> list[dict]:
        """Live positions light of a few flights by callsign: 6 credits per returned flight."""
        if not callsigns:
            return []
        return self._batched("/live/flight-positions/light", "callsigns", callsigns)

    def flight_summaries(self, fr24_ids: list[str]) -> list[dict]:
        rows: list[dict] = []
        for i in range(0, len(fr24_ids), MAX_IDS_PER_CALL):
            chunk = fr24_ids[i : i + MAX_IDS_PER_CALL]
            rows.extend(self._get("/flight-summary/full", {"flight_ids": ",".join(chunk)}))
        return rows

    def summary_light(self, params: dict) -> list[dict]:
        """Flight summary light: 1 credit per live flight, 2 per flight up to 30 days old."""
        return self._get("/flight-summary/light", params)

    def summary_light_by_ids(self, fr24_ids: list[str]) -> list[dict]:
        # The flight summary guide allows at most 10 ids per query (the OpenAPI says 15).
        rows: list[dict] = []
        for i in range(0, len(fr24_ids), 10):
            chunk = fr24_ids[i : i + 10]
            rows.extend(self.summary_light({"flight_ids": ",".join(chunk)}))
        return rows

    def summary_count(self, params: dict) -> int:
        """How many flights a summary query would return (15% of the full cost, min 1)."""
        url = f"{self.prefix}/flight-summary/count"
        self.calls += 1
        response = self._http.get(url, params=params, headers=self._headers)
        self._spent.append((datetime.now(UTC), 1))
        self.total_spent += 1
        if response.status_code >= 400:
            raise ProviderError(f"FR24 {url}: erro {response.status_code}: {response.text[:300]}")
        return int(response.json().get("record_count", 0))

    def usage(self, period: str = "24h") -> list[dict]:
        """Credits spent per endpoint in the period (24h, 7d, 30d, 1y)."""
        return self._get("/usage", {"period": period})

    def flight_track(self, fr24_id: str) -> list[dict]:
        data = self._get("/flight-tracks", {"flight_id": fr24_id})
        return (data[0].get("tracks") or []) if data else []


def _box(key: str) -> tuple[float, float, float, float]:
    """North, south, west, east of a quadtree key (digits 0 NW, 1 NE, 2 SW, 3 SE)."""
    north, south, west, east = 90.0, -90.0, -180.0, 180.0
    for q in key:
        mid_lat, mid_lon = (north + south) / 2, (west + east) / 2
        north, south = (north, mid_lat) if q in "01" else (mid_lat, south)
        west, east = (west, mid_lon) if q in "02" else (mid_lon, east)
    return north, south, west, east


def _bounds(key: str) -> str:
    """FR24 ``bounds``: north,south,west,east."""
    return ",".join(f"{v:.3f}" for v in _box(key))


def _merge_quiet_areas(counts: dict[str, int], cap: int) -> list[str]:
    """Areas for the next cycle: four sibling areas with few flights in all become their parent
    again (fewer calls; the 1-credit empty answers stop)."""
    areas = dict(counts)
    merged = True
    while merged:
        merged = False
        for key in sorted(areas, key=len, reverse=True):
            if not key or key not in areas:
                continue
            parent = key[:-1]
            siblings = [parent + q for q in "0123"]
            if all(s in areas for s in siblings):
                total = sum(areas[s] for s in siblings)
                if total < cap // 2:
                    for s in siblings:
                        del areas[s]
                    areas[parent] = total
                    merged = True
    return sorted(areas) or [""]
