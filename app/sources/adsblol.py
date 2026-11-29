"""adsb.lol API — free route lookup by callsign, plus live positions.

Docs: https://api.adsb.lol/docs (OpenAPI: /api/openapi.json). Data license: ODbL 1.0.

Calls
- ``POST /api/0/routeset`` {"planes": [{"callsign", "lat", "lng"}]}: plausible route for each
  callsign, from the Virtual Radar Server standing data. Free: not counted in the daily quota.
- ``GET /v2/callsign/{callsign}``: live aircraft with that callsign. Metered.
- ``GET /v2/point/{lat}/{lon}/{radius}``: live aircraft within ``radius`` nm. Metered.

Quota for metered calls: 500 requests a day per IP without a key; ``x-api-key`` raises it.

The routeset response schema is not in the OpenAPI document. The fields read here
(``airline_code``, ``number``, ``airport_codes``, ``_airports``, ``plausible``) follow what the
adsb.lol map uses; confirm on the first live call.
"""

import httpx

from app.sources.budget import Budget
from app.sources.convert import as_int, clean, parse_time
from app.sources.http import JsonHttp
from app.sources.models import AircraftState, Airport, Route

SOURCE = "adsblol"
BASE_URL = "https://api.adsb.lol"
PLANES_PER_ROUTESET = 100


def _airport(a: dict) -> Airport:
    return Airport(
        icao=clean(a.get("icao")),
        iata=clean(a.get("iata")),
        name=a.get("name"),
        latitude=a.get("lat"),
        longitude=a.get("lon"),
    )


def route_from(item: dict) -> Route | None:
    """None when adsb.lol has no route for the callsign."""
    callsign = clean(item.get("callsign"))
    airports = [_airport(a) for a in item.get("_airports") or [] if isinstance(a, dict)]
    if not airports:
        codes = [c for c in str(item.get("airport_codes") or "").split("-") if len(c) == 4]
        airports = [Airport(icao=c.upper()) for c in codes]
    if not callsign or len(airports) < 2:
        return None
    airline = clean(item.get("airline_code"))
    number = clean(item.get("number"))
    plausible = item.get("plausible")
    return Route(
        callsign=callsign,
        source=SOURCE,
        origin=airports[0],
        destination=airports[-1],
        stops=tuple(airports[1:-1]),
        airline_icao=airline,
        flight_number=f"{airline}{number}" if airline and number else None,
        plausible=None if plausible is None else bool(plausible),
    )


def state_from(ac: dict, now_ms: float | None) -> AircraftState | None:
    if ac.get("lat") is None or ac.get("lon") is None:
        return None
    seen = ac.get("seen_pos", ac.get("seen", 0)) or 0
    observed = parse_time(((now_ms or 0) / 1000) - seen) if now_ms else None
    alt = ac.get("alt_baro")
    on_ground = alt == "ground"
    return AircraftState(
        source=SOURCE,
        icao24=str(ac.get("hex", "")).lower(),
        callsign=clean(ac.get("flight")),
        latitude=ac["lat"],
        longitude=ac["lon"],
        observed_at=observed,
        on_ground=on_ground,
        altitude_ft=0 if on_ground else as_int(alt if alt is not None else ac.get("alt_geom")),
        ground_speed_kt=as_int(ac.get("gs")),
        heading_deg=(as_int(ac.get("track")) or 0) % 360 if ac.get("track") is not None else None,
        vertical_rate_fpm=as_int(ac.get("baro_rate", ac.get("geom_rate"))),
        squawk=clean(ac.get("squawk")),
        category=ac.get("category"),
    )


class AdsbLolClient:
    def __init__(
        self,
        budget: Budget,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.budget = budget
        headers = {"Accept": "application/json"}
        if api_key:
            headers["x-api-key"] = api_key
        self._http = JsonHttp(SOURCE, BASE_URL, headers=headers, transport=transport)

    def routes(self, planes: list[tuple[str, float, float]]) -> dict[str, Route]:
        """(callsign, lat, lon) -> route, for the callsigns adsb.lol knows. Free call."""
        out: dict[str, Route] = {}
        for i in range(0, len(planes), PLANES_PER_ROUTESET):
            chunk = planes[i : i + PLANES_PER_ROUTESET]
            body = self._http.post(
                "/api/0/routeset",
                json={"planes": [{"callsign": c, "lat": la, "lng": lo} for c, la, lo in chunk]},
            )
            for item in body or []:
                route = route_from(item) if isinstance(item, dict) else None
                if route:
                    out[route.callsign] = route
        return out

    def _metered(self, path: str) -> list[AircraftState]:
        self.budget.check(SOURCE, 1)
        body = self._http.get(path)
        self.budget.charge(SOURCE, 1)
        now_ms = (body or {}).get("now")
        return [s for s in (state_from(a, now_ms) for a in (body or {}).get("ac") or []) if s]

    def by_callsign(self, callsign: str) -> list[AircraftState]:
        return self._metered(f"/v2/callsign/{callsign}")

    def around(self, lat: float, lon: float, radius_nm: float) -> list[AircraftState]:
        return self._metered(f"/v2/point/{lat}/{lon}/{radius_nm}")
