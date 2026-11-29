"""OpenSky Network REST API — live positions of every aircraft.

Docs: https://openskynetwork.github.io/opensky-api/rest.html

Calls
- ``POST {auth}/token``: OAuth2 client credentials; the token lasts 30 min.
- ``GET /api/states/all`` [lamin, lomin, lamax, lomax]: every aircraft in the area, or in the
  world when no area is given.

Cost: credits per call by area size: <= 25 sq deg 1, <= 100 2, <= 400 3, larger or world 4.
4,000 credits a day for a registered account. ``X-Rate-Limit-Remaining`` says what is left;
when it runs out the API answers 429 with ``X-Rate-Limit-Retry-After-Seconds``.

A state vector has no origin or destination.
"""

import time

import httpx

from app.sources.budget import Budget
from app.sources.convert import M_TO_FT, MS_TO_FPM, MS_TO_KT, callsign_matches, clean, parse_time
from app.sources.http import AuthError, JsonHttp
from app.sources.models import AircraftState, SourceUsage

SOURCE = "opensky"
API_URL = "https://opensky-network.org/api"
AUTH_URL = "https://auth.opensky-network.org"
TOKEN_PATH = "/auth/realms/opensky-network/protocol/openid-connect/token"

BBox = tuple[float, float, float, float]


def credits_for(bbox: BBox | None) -> int:
    if bbox is None:
        return 4
    lamin, lomin, lamax, lomax = bbox
    area = abs(lamax - lamin) * abs(lomax - lomin)
    if area <= 25:
        return 1
    if area <= 100:
        return 2
    if area <= 400:
        return 3
    return 4


def state_from_vector(s: list) -> AircraftState | None:
    """Index layout from the docs: 0 icao24, 1 callsign, 3 time_position, 4 last_contact,
    5 lon, 6 lat, 7 baro_altitude (m), 8 on_ground, 9 velocity (m/s), 10 true_track,
    11 vertical_rate (m/s), 13 geo_altitude (m), 14 squawk, 17 category."""
    when = s[3] or s[4]
    if s[5] is None or s[6] is None or not when:
        return None
    on_ground = bool(s[8])
    alt_m = s[7] if s[7] is not None else (s[13] if len(s) > 13 else None)
    return AircraftState(
        source=SOURCE,
        icao24=str(s[0]).lower(),
        callsign=clean(s[1]),
        latitude=s[6],
        longitude=s[5],
        observed_at=parse_time(when),
        on_ground=on_ground,
        altitude_ft=0 if on_ground else (round(alt_m * M_TO_FT) if alt_m is not None else None),
        ground_speed_kt=max(round(s[9] * MS_TO_KT), 0) if s[9] is not None else None,
        heading_deg=round(s[10]) % 360 if s[10] is not None else None,
        vertical_rate_fpm=round(s[11] * MS_TO_FPM) if s[11] is not None else None,
        squawk=clean(s[14]) if len(s) > 14 else None,
        category=str(s[17]) if len(s) > 17 and s[17] is not None else None,
    )


class OpenSkyClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        budget: Budget,
        transport: httpx.BaseTransport | None = None,
        clock=time.monotonic,
    ):
        self._id, self._secret = client_id, client_secret
        self.budget = budget
        self.last_states: list[AircraftState] = []
        """Every aircraft of the last snapshot, before the airline filter (for the comparison)."""
        self.clock = clock
        self._api = JsonHttp(
            SOURCE,
            API_URL,
            transport=transport,
            retry_after_headers=("X-Rate-Limit-Retry-After-Seconds",),
        )
        self._auth = JsonHttp(SOURCE, AUTH_URL, transport=transport)
        self._token: str | None = None
        self._token_until = 0.0
        self.remaining: int | None = None

    def _bearer(self) -> str:
        if self._token and self.clock() < self._token_until:
            return self._token
        body = self._auth.post(
            TOKEN_PATH,
            data={
                "grant_type": "client_credentials",
                "client_id": self._id,
                "client_secret": self._secret,
            },
        )
        self._token = body["access_token"]
        self._token_until = self.clock() + max(int(body.get("expires_in", 1800)) - 120, 60)
        return self._token

    def _states_request(self, params: dict):
        headers = {"Authorization": f"Bearer {self._bearer()}"}
        return self._api.request("GET", "/states/all", params=params, headers=headers)

    def states(self, bbox: BBox | None = None) -> list[AircraftState]:
        """Every aircraft in ``bbox`` (or the world)."""
        cost = credits_for(bbox)
        self.budget.check(SOURCE, cost)
        params = {}
        if bbox is not None:
            params = dict(zip(("lamin", "lomin", "lamax", "lomax"), bbox, strict=True))
        try:
            body, response = self._states_request(params)
        except AuthError:
            self._token = None  # expired early: new token, one retry (as the docs advise)
            body, response = self._states_request(params)
        self.budget.charge(SOURCE, cost)
        remaining = response.headers.get("X-Rate-Limit-Remaining")
        if remaining and remaining.lstrip("-").isdigit():
            self.remaining = int(remaining)
            bucket = self.budget.buckets.get(SOURCE)
            if bucket is not None:
                self.budget.sync(SOURCE, bucket.limit - self.remaining)
        vectors = (body or {}).get("states") or []
        self.last_states = [st for st in (state_from_vector(v) for v in vectors) if st is not None]
        return self.last_states

    def airline_states(self, airlines: list[str], bbox: BBox | None = None) -> list[AircraftState]:
        return [s for s in self.states(bbox) if callsign_matches(s.callsign, airlines)]

    def usage(self) -> SourceUsage:
        bucket = self.budget.buckets.get(SOURCE)
        return SourceUsage(
            source=SOURCE,
            unit="credits",
            used=bucket.used if bucket else 0,
            limit=bucket.limit if bucket else None,
            remaining=self.remaining,
        )
