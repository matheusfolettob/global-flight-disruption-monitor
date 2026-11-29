"""FlightAware AeroAPI (Personal tier) — flight status with an explicit ``diverted`` flag.

Docs: https://www.flightaware.com/aeroapi/portal
Auth: ``x-apikey`` header. Personal tier: up to US$ 5 free a month, 10 result sets a minute,
no push alerts.

Calls
- ``GET /flights/{ident}`` (ident_type=designator): recent and upcoming flights for a flight
  number such as VLG1234 or VY1234; each has ``diverted``, ``cancelled``, ``status``, origin,
  destination and times. US$ 0.005 per result set (page of up to 15 flights).
- ``GET /flights/{fa_flight_id}/track``: positions of one flight. US$ 0.012.
- ``GET /account/usage``: what the account has spent.

Known caveat: users report diversions that AeroAPI never flagged, so ``diverted`` is one
signal among others, never the only one.
"""

from datetime import datetime

import httpx

from app.sources.budget import Budget
from app.sources.convert import as_int, clean, parse_time
from app.sources.http import JsonHttp, RateLimiter
from app.sources.models import AeroFlight, SourceUsage, TrackPoint

SOURCE = "aeroapi"
BASE_URL = "https://aeroapi.flightaware.com/aeroapi"
PRICE_FLIGHTS = 0.005
PRICE_TRACK = 0.012
RESULT_SETS_PER_MINUTE = 10


def _code(airport: dict | None) -> str | None:
    if not airport:
        return None
    return clean(airport.get("code_icao") or airport.get("code"))


def flight_from(f: dict) -> AeroFlight:
    return AeroFlight(
        fa_flight_id=f.get("fa_flight_id", ""),
        ident=f.get("ident", ""),
        ident_icao=f.get("ident_icao"),
        ident_iata=f.get("ident_iata"),
        registration=f.get("registration"),
        origin_icao=_code(f.get("origin")),
        destination_icao=_code(f.get("destination")),
        diverted=bool(f.get("diverted")),
        cancelled=bool(f.get("cancelled")),
        status=f.get("status"),
        actual_off=parse_time(f.get("actual_off")),
        actual_on=parse_time(f.get("actual_on")),
        scheduled_out=parse_time(f.get("scheduled_out")),
    )


class AeroApiClient:
    def __init__(
        self,
        api_key: str,
        budget: Budget,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: RateLimiter | None = None,
    ):
        self.budget = budget
        self._http = JsonHttp(
            SOURCE,
            BASE_URL,
            headers={"x-apikey": api_key, "Accept": "application/json"},
            transport=transport,
            rate_limiter=rate_limiter or RateLimiter(RESULT_SETS_PER_MINUTE),
        )

    def flights(
        self, ident: str, start: datetime | None = None, end: datetime | None = None
    ) -> list[AeroFlight]:
        """One result set at most (max_pages=1), so one call never costs more than US$ 0.005."""
        self.budget.check(SOURCE, PRICE_FLIGHTS)
        params = {"ident_type": "designator", "max_pages": 1}
        if start:
            params["start"] = start.isoformat()
        if end:
            params["end"] = end.isoformat()
        body = self._http.get(f"/flights/{ident}", params=params)
        self.budget.charge(SOURCE, PRICE_FLIGHTS * max(int((body or {}).get("num_pages") or 1), 1))
        return [flight_from(f) for f in (body or {}).get("flights") or []]

    def current_flight(self, ident: str) -> AeroFlight | None:
        """The flight in the air now, or the one that departed most recently."""
        flights = [f for f in self.flights(ident) if f.actual_off]
        return max(flights, key=lambda f: f.actual_off, default=None)

    def track(self, fa_flight_id: str) -> list[TrackPoint]:
        self.budget.check(SOURCE, PRICE_TRACK)
        body = self._http.get(f"/flights/{fa_flight_id}/track")
        self.budget.charge(SOURCE, PRICE_TRACK)
        out = []
        for p in (body or {}).get("positions") or []:
            if p.get("latitude") is None or not p.get("timestamp"):
                continue
            alt = as_int(p.get("altitude"))  # AeroAPI altitude is in hundreds of feet
            out.append(
                TrackPoint(
                    source=SOURCE,
                    observed_at=parse_time(p["timestamp"]),
                    latitude=p["latitude"],
                    longitude=p["longitude"],
                    altitude_ft=alt * 100 if alt is not None else None,
                    ground_speed_kt=as_int(p.get("groundspeed")),
                    heading_deg=as_int(p.get("heading")),
                )
            )
        return out

    def usage(self) -> SourceUsage:
        body = self._http.get("/account/usage") or {}
        cost = float(body.get("total_cost") or 0)
        self.budget.sync(SOURCE, cost)
        return SourceUsage(
            source=SOURCE,
            unit="usd",
            used=cost,
            extra={"calls": body.get("total_calls"), "pages": body.get("total_pages")},
        )
