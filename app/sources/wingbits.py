"""Wingbits Customer API: live positions from the Wingbits ADS-B network (B20).

Docs: https://customer-api.wingbits.com/docs (OpenAPI: /docs/openapi.json)
Auth: ``x-api-key`` header. Plan: participant Starter, 30,000 requests a month.

Calls
- ``GET /v1/account/usage``: plan, per-minute limit, monthly quota and ``geoQueryMaxNm``
  (largest area allowed per query). Free: does not use the monthly quota.
- ``POST /v1/flights``: several areas in one request, results per ``alias``. Used for the
  15-minute snapshot of the network and the 2-minute watch.
- ``GET /v1/flights/{id}``: one live aircraft with every field, including the altitude and
  heading selected on the autopilot and the emergency status (confirmation).
- ``GET /v1/flights/{id}/path``: the track (once per alert, for its map).

Confirmed on the first real run (2026-11-29): a batch of areas counts as one request; the
participant plan allows 150 nm per query and 12 requests a minute; a batch takes up to 80
areas (100 answered 403).
"""

import httpx

from app.sources.budget import Budget
from app.sources.convert import as_int, clean, parse_time
from app.sources.http import JsonHttp, RateLimiter
from app.sources.models import AircraftState, AutopilotState, SourceUsage, TrackPoint

SOURCE = "wingbits"
BASE_URL = "https://customer-api.wingbits.com"
AREAS_PER_BATCH = 80  # tested 2026-11-29: 80 accepted, 100 refused (403)
REQUESTS_PER_MINUTE = 12  # participant plan; /usage updates it


def state_from(row: dict) -> AircraftState | None:
    if row.get("la") is None or row.get("lo") is None or not row.get("ra"):
        return None
    on_ground = bool(row.get("og"))
    return AircraftState(
        source=SOURCE,
        icao24=str(row["h"]).lower(),
        callsign=clean(row.get("f")),
        latitude=row["la"],
        longitude=row["lo"],
        observed_at=parse_time(row["ra"]),
        on_ground=on_ground,
        altitude_ft=0
        if on_ground
        else as_int(row.get("ab") if row.get("ab") is not None else row.get("ag")),  # fmt: skip
        ground_speed_kt=as_int(row.get("gs")),
        heading_deg=(as_int(row.get("th")) or 0) % 360 if row.get("th") is not None else None,
        vertical_rate_fpm=as_int(row.get("br")),
        squawk=clean(row.get("sq")),
        category=row.get("c"),
    )


class WingbitsClient:
    def __init__(
        self,
        api_key: str,
        budget: Budget,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: RateLimiter | None = None,
    ):
        self.budget = budget
        self.limiter = rate_limiter or RateLimiter(REQUESTS_PER_MINUTE)
        self.max_area_nm: float | None = None
        """Largest query side allowed by the plan (from /usage); None = unknown or no limit."""
        self._http = JsonHttp(
            SOURCE,
            BASE_URL,
            headers={"x-api-key": api_key, "Accept": "application/json"},
            transport=transport,
            rate_limiter=self.limiter,
        )

    # --- account ---

    def usage(self) -> SourceUsage:
        """Free call. Also syncs the budget, the per-minute limit and the max area."""
        body = self._http.get("/v1/account/usage")
        self.max_area_nm = (body.get("features") or {}).get("geoQueryMaxNm")
        per_minute = body.get("rateLimitPerMinute")
        if per_minute:
            self.limiter.per_minute = int(per_minute)
        self.budget.sync(SOURCE, body.get("monthlyUsed", 0))
        return SourceUsage(
            source=SOURCE,
            unit="requests",
            used=body.get("monthlyUsed", 0),
            limit=body.get("monthlyLimit"),
            remaining=body.get("monthlyRemaining"),
            resets_at=parse_time(body.get("periodResetAt")),
            extra={
                "plan": body.get("plan"),
                "rate_limit_per_minute": per_minute,
                "max_area_nm": self.max_area_nm,
            },
        )

    # --- positions ---

    def _paid_get(self, path: str, params: dict | None = None, cost: int = 1):
        self.budget.check(SOURCE, cost)
        body = self._http.get(path, params=params)
        self.budget.charge(SOURCE, cost)
        return body

    def flights_batch(self, areas: list[dict]) -> dict[str, list[AircraftState]]:
        """Several areas in one request. Each area: alias, by, la, lo, w/h or rad, unit."""
        out: dict[str, list[AircraftState]] = {}
        for i in range(0, len(areas), AREAS_PER_BATCH):
            chunk = areas[i : i + AREAS_PER_BATCH]
            self.budget.check(SOURCE, 1)
            body = self._http.post("/v1/flights", json=chunk)
            self.budget.charge(SOURCE, 1)  # one request per batch, confirmed on 2026-11-29
            for item in body or []:
                states = [s for s in (state_from(r) for r in item.get("data") or []) if s]
                out[item.get("alias", "")] = states
        return out

    # --- one flight ---

    def flight(self, icao24: str) -> tuple[AircraftState | None, AutopilotState | None]:
        """Live aircraft with the autopilot fields; (None, None) when it is no longer live."""
        body = self._paid_get(f"/v1/flights/{icao24}")
        row = (body or {}).get("flight")
        if not row:
            return None, None
        state = state_from(row)
        autopilot = AutopilotState(
            icao24=str(row.get("h", icao24)).lower(),
            observed_at=parse_time(row.get("ra")),
            selected_altitude_ft=as_int(row.get("nam")),
            selected_heading_deg=as_int(row.get("nh")),
            baro_rate_fpm=as_int(row.get("br")),
            emergency=row.get("em") if row.get("em") not in (None, "none") else None,
            nav_modes=tuple(row.get("nm") or ()),
        )
        return state, autopilot

    def path(self, icao24: str) -> list[TrackPoint]:
        body = self._paid_get(f"/v1/flights/{icao24}/path")
        points = ((body or {}).get("flight") or {}).get("path") or []
        out = []
        for p in points:
            if p.get("latitude") is None or p.get("timestamp") is None:
                continue
            out.append(
                TrackPoint(
                    source=SOURCE,
                    observed_at=parse_time(p["timestamp"]),
                    latitude=p["latitude"],
                    longitude=p["longitude"],
                    altitude_ft=as_int(p.get("altitude")),
                )
            )
        return sorted(out, key=lambda t: t.observed_at)
