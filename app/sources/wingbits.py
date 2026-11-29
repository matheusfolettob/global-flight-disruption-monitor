"""Wingbits Customer API — live positions from the Wingbits ADS-B network.

Docs: https://customer-api.wingbits.com/docs (OpenAPI: /docs/openapi.json)
Auth: ``x-api-key`` header. Plan: participant Starter, 30,000 requests a month.

Calls
- ``GET /v1/account/usage``: plan, per-minute limit, monthly quota and ``geoQueryMaxNm``
  (largest area allowed per query). Free: does not use the monthly quota.
- ``GET /v1/flights`` by=box (la, lo, w, h) or by=radius (la, lo, rad), unit nm: positions.
- ``POST /v1/flights``: several areas in one request, results per ``alias``.
- ``GET /v1/flights/search?query=``: one live flight by callsign, hex, registration or IATA
  flight number (``null`` when not visible).
- ``GET /v1/flights/{id}``: one live aircraft with every field, including the altitude and
  heading selected on the autopilot and the emergency status.
- ``GET /v1/flights/{id}/path``: the track.
- ``GET /v1/flights/details/{icao24}`` and ``POST /v1/flights/details`` (up to 100):
  registration, type and operator.

Confirmed on the first real run (2026-11-29): a batch of areas counts as one request; the
participant plan allows 150 nm per query and 12 requests a minute; a batch takes up to 80
areas (100 answered 403). Still assumed: ``{id}``
in /flights/{id} is the ICAO hex. With 150 nm areas Wingbits cannot cover Europe every
2 minutes within 30,000 requests a month: it follows suspected flights, OpenSky covers the map.
"""

import math

import httpx

from app.sources.budget import Budget
from app.sources.convert import as_int, callsign_matches, clean, parse_time
from app.sources.http import JsonHttp, RateLimiter
from app.sources.models import (
    AircraftDetails,
    AircraftState,
    AutopilotState,
    SourceUsage,
    TrackPoint,
)

SOURCE = "wingbits"
BASE_URL = "https://customer-api.wingbits.com"
MAX_DETAILS_PER_CALL = 100
AREAS_PER_BATCH = 80  # tested 2026-11-29: 80 accepted, 100 refused (403)

BBox = tuple[float, float, float, float]


def split_area(bbox: BBox, max_nm: float) -> list[dict]:
    """Cover ``bbox`` with boxes no larger than ``max_nm`` on each side (nautical miles)."""
    lamin, lomin, lamax, lomax = bbox
    rows = max(1, math.ceil((lamax - lamin) * 60 / max_nm))
    row_deg = (lamax - lamin) / rows
    boxes = []
    for r in range(rows):
        la = lamin + row_deg * (r + 0.5)
        width_nm = (lomax - lomin) * 60 * math.cos(math.radians(la))
        cols = max(1, math.ceil(width_nm / max_nm))
        col_deg = (lomax - lomin) / cols
        for c in range(cols):
            lo = lomin + col_deg * (c + 0.5)
            boxes.append(
                {
                    "alias": f"r{r}c{c}",
                    "by": "box",
                    "la": round(la, 4),
                    "lo": round(lo, 4),
                    "w": round(min(width_nm / cols, max_nm), 1),
                    "h": round(min(row_deg * 60, max_nm), 1),
                    "unit": "nm",
                }
            )
    return boxes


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


def details_from(d: dict) -> AircraftDetails:
    return AircraftDetails(
        icao24=str(d.get("icao24", "")).lower(),
        registration=d.get("registration"),
        type_code=d.get("typecode") or d.get("icaoAircraftType"),
        model=d.get("model"),
        operator=d.get("operator"),
        operator_icao=d.get("operatorIcao"),
        operator_iata=d.get("operatorIata"),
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
        self.limiter = rate_limiter or RateLimiter(None)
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

    def flights_box(self, la: float, lo: float, w_nm: float, h_nm: float) -> list[AircraftState]:
        rows = self._paid_get(
            "/v1/flights", {"by": "box", "la": la, "lo": lo, "w": w_nm, "h": h_nm, "unit": "nm"}
        )
        return [s for s in (state_from(r) for r in rows or []) if s]

    def flights_radius(self, la: float, lo: float, rad_nm: float) -> list[AircraftState]:
        rows = self._paid_get(
            "/v1/flights", {"by": "radius", "la": la, "lo": lo, "rad": rad_nm, "unit": "nm"}
        )
        return [s for s in (state_from(r) for r in rows or []) if s]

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

    def flights_in(self, bbox: BBox, default_max_nm: float = 150) -> list[AircraftState]:
        """Every aircraft in ``bbox``, split into boxes the plan accepts, one entry per hex."""
        areas = split_area(bbox, self.max_area_nm or default_max_nm)
        latest: dict[str, AircraftState] = {}
        for states in self.flights_batch(areas).values():
            for s in states:
                if s.icao24 not in latest or s.observed_at > latest[s.icao24].observed_at:
                    latest[s.icao24] = s
        return list(latest.values())

    def airline_states(self, airlines: list[str], bbox: BBox) -> list[AircraftState]:
        return [s for s in self.flights_in(bbox) if callsign_matches(s.callsign, airlines)]

    # --- one flight ---

    def search(self, query: str) -> AircraftState | None:
        """Callsign (VLG24CL), hex, registration or IATA flight number (VY1234)."""
        body = self._paid_get("/v1/flights/search", {"query": query})
        row = (body or {}).get("flight")
        return state_from(row) if row else None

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

    # --- aircraft registry ---

    def details(self, icao24: str) -> AircraftDetails | None:
        self.budget.check(SOURCE, 1)
        body, _ = self._http.request("GET", f"/v1/flights/details/{icao24}", allow_404=True)
        self.budget.charge(SOURCE, 1)
        return details_from(body) if body else None

    def details_batch(self, icao24s: list[str]) -> dict[str, AircraftDetails | None]:
        out: dict[str, AircraftDetails | None] = {}
        for i in range(0, len(icao24s), MAX_DETAILS_PER_CALL):
            chunk = icao24s[i : i + MAX_DETAILS_PER_CALL]
            self.budget.check(SOURCE, 1)
            body = self._http.post("/v1/flights/details", json={"icao24s": chunk})
            self.budget.charge(SOURCE, 1)
            for item in body or []:
                d = item.get("details")
                out[str(item.get("icao24", "")).lower()] = details_from(d) if d else None
        return out
