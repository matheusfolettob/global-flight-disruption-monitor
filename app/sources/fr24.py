"""Flightradar24 API (Explorer plan): the list of flights, from flight summary light (B19).

Docs: https://fr24api.flightradar24.com/docs
Auth: ``Authorization: Bearer <token>`` and ``Accept-Version: v1``.

Calls
- ``GET /api/flight-summary/light``: origin, planned destination (``dest_icao``), actual
  destination (``dest_icao_actual``, "if diverted"), takeoff, landing, ``flight_ended``.
  Filters used: ``operating_as`` (an airline's ICAO code) with ``flight_datetime_from``/``to``
  for the list (the window is matched against ``first_seen``); ``callsigns`` (up to 15, with a
  window) for an aircraft Wingbits sees that the list missed; ``flight_ids`` (up to 15, no
  window) to look at given flights again (confirmation, closure).
  ``flight_datetime_to`` must be later than ``flight_datetime_from`` at second precision, or
  the call answers 400 (2026-12-01): windows are whole seconds and never shorter than 1 min.
- ``GET /api/usage?period=24h|7d|30d|1y``: credits spent per endpoint. No credit cost.

Cost: summary light = 1 credit per live flight, 2 per ended flight; an empty answer costs 1.
Limits on Explorer: 60,000 credits a month, 10 requests a minute, 20 results per response.
Live positions (6-8 credits per flight) and tracks (40) are deliberately not used.
"""

from datetime import UTC, datetime, timedelta

import httpx

from app.sources.budget import Budget
from app.sources.convert import clean, parse_time
from app.sources.http import BadRequest, JsonHttp, RateLimiter
from app.sources.models import FlightSummary, SourceUsage

SOURCE = "fr24"
BASE_URL = "https://fr24api.flightradar24.com"
MAX_VALUES_PER_QUERY = 15
REQUESTS_PER_MINUTE = 10
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
PAGE = 20  # results per response on Explorer
MIN_WINDOW = timedelta(minutes=5)  # a full window is halved down to this
SHORTEST = timedelta(minutes=1)  # a leftover shorter than this joins the window before it


def summary_cost(rows: list[dict]) -> int:
    if not rows:
        return 1
    return sum(2 if r.get("flight_ended") else 1 for r in rows)


def summary_from(r: dict) -> FlightSummary:
    return FlightSummary(
        fr24_id=str(r.get("fr24_id")),
        callsign=clean(r.get("callsign")),
        flight=clean(r.get("flight")),
        operating_as=clean(r.get("operating_as") or r.get("operated_as")),
        registration=clean(r.get("reg")),
        aircraft_type=clean(r.get("type")),
        icao24=(r.get("hex") or "").lower() or None,
        origin_icao=clean(r.get("orig_icao")),
        planned_destination_icao=clean(r.get("dest_icao")),
        actual_destination_icao=clean(r.get("dest_icao_actual")),
        takeoff_at=parse_time(r.get("datetime_takeoff")),
        landed_at=parse_time(r.get("datetime_landed")),
        first_seen=parse_time(r.get("first_seen")),
        last_seen=parse_time(r.get("last_seen")),
        ended=bool(r.get("flight_ended")),
    )


def whole_seconds(t: datetime) -> datetime:
    return t.replace(microsecond=0)


def windows(since: datetime, until: datetime, size: timedelta) -> list[tuple[datetime, datetime]]:
    """``since``-``until`` cut into windows of ``size``, in whole seconds; a leftover shorter
    than a minute joins the window before it, so FR24 never gets an empty window."""
    since, until = whole_seconds(since), whole_seconds(until)
    out: list[tuple[datetime, datetime]] = []
    t = since
    while t < until:
        end = min(t + size, until)
        if out and end - t < SHORTEST:
            out[-1] = (out[-1][0], end)
        else:
            out.append((t, end))
        t = end
    return out


class FR24Client:
    def __init__(
        self,
        token: str,
        budget: Budget,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: RateLimiter | None = None,
        clock=lambda: datetime.now(UTC),
    ):
        self.budget = budget
        self.clock = clock
        self._http = JsonHttp(
            SOURCE,
            BASE_URL,
            headers={
                "Accept": "application/json",
                "Accept-Version": "v1",
                "Authorization": f"Bearer {token}",
            },
            transport=transport,
            rate_limiter=rate_limiter or RateLimiter(REQUESTS_PER_MINUTE),
        )

    def _summaries(self, params: dict, worst_case: int) -> list[FlightSummary]:
        self.budget.check(SOURCE, worst_case)
        body = self._http.get("/api/flight-summary/light", params=params)
        rows = (body or {}).get("data") or []
        self.budget.charge(SOURCE, summary_cost(rows))
        return [summary_from(r) for r in rows if r.get("fr24_id")]

    def _window(self, since: datetime, until: datetime) -> dict:
        return {
            "flight_datetime_from": since.astimezone(UTC).strftime(TIME_FORMAT),
            "flight_datetime_to": until.astimezone(UTC).strftime(TIME_FORMAT),
        }

    def summaries_by_callsigns(
        self, callsigns: list[str], since: datetime, until: datetime
    ) -> list[FlightSummary]:
        """Flights with these callsigns first seen in the window, 15 callsigns per request."""
        out: list[FlightSummary] = []
        for i in range(0, len(callsigns), MAX_VALUES_PER_QUERY):
            chunk = callsigns[i : i + MAX_VALUES_PER_QUERY]
            params = {"callsigns": ",".join(chunk), **self._window(since, until)}
            out += self._summaries(params, worst_case=2 * PAGE)
        return out

    def summaries_by_ids(self, fr24_ids: list[str]) -> list[FlightSummary]:
        """Given flights again, 15 per request (1 credit per live flight, 2 per ended)."""
        out: list[FlightSummary] = []
        for i in range(0, len(fr24_ids), MAX_VALUES_PER_QUERY):
            chunk = fr24_ids[i : i + MAX_VALUES_PER_QUERY]
            out += self._summaries({"flight_ids": ",".join(chunk)}, worst_case=2 * len(chunk))
        return out

    def summaries_by_operator(
        self,
        airline: str,
        since: datetime,
        until: datetime,
        window: timedelta = timedelta(minutes=15),
    ) -> list[FlightSummary]:
        """Every flight operated by ``airline`` first seen between ``since`` and ``until``.

        A response holds at most 20 flights, so the period is asked in 15-minute windows (a
        busy Vueling quarter-hour has fewer than 20 departures); a full window is asked again
        in two halves, never below 5 minutes. Flights are matched on ``first_seen``, so a
        flight belongs to one window only. An empty window still costs 1 credit.
        """
        found: dict[str, FlightSummary] = {}
        todo = windows(since, until, window)
        while todo:
            a, b = todo.pop(0)
            params = {"operating_as": airline.upper(), **self._window(a, b)}
            rows = self._summaries(params, worst_case=2 * PAGE)
            for r in rows:
                found[r.fr24_id] = r
            if len(rows) >= PAGE and b - a > MIN_WINDOW:  # maybe cut off: ask both halves
                mid = a + (b - a) / 2
                todo[:0] = [(a, mid), (mid, b)]
        return list(found.values())

    def usage(self, period: str = "24h") -> SourceUsage:
        if period not in {"24h", "7d", "30d", "1y"}:
            raise BadRequest(SOURCE, f"invalid usage period {period!r}")
        body = self._http.get("/api/usage", params={"period": period})
        rows = (body or {}).get("data") or []
        credits = sum(int(r.get("credits", 0)) for r in rows)
        if period == "24h":
            self.budget.sync(SOURCE, credits)
        return SourceUsage(
            source=SOURCE,
            unit="credits",
            used=credits,
            extra={"period": period, "by_endpoint": {r.get("endpoint"): r for r in rows}},
        )
