"""Minimal OpenSky REST client (https://openskynetwork.github.io/opensky-api/rest.html).

- Auth: OAuth2 client credentials only (basic auth is no longer accepted); tokens last 30 min.
- ``GET /api/states/all`` with a bounding box. Cost per call by box area: <= 25 sq deg 1
  credit, 25-100: 2, 100-400: 3, > 400 or global: 4. Standard users get 4,000 credits a day,
  active feeders 8,000.
- A state vector has callsign, position, altitude, on_ground, speed and track, but no origin
  or destination: those come from Flightradar24.
"""

import logging
import time
from datetime import UTC, datetime

import httpx

from app.domain.models import FlightPosition
from app.providers.base import ProviderError, ProviderRateLimitedError, ProviderUnavailableError

logger = logging.getLogger(__name__)

API_URL = "https://opensky-network.org/api"
TOKEN_URL = (
    "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
)
M_TO_FT = 3.28084
MS_TO_KT = 1.94384
MS_TO_FPM = 196.850


def credits_per_call(lamin: float, lomin: float, lamax: float, lomax: float) -> int:
    area = abs(lamax - lamin) * abs(lomax - lomin)
    if area <= 25:
        return 1
    if area <= 100:
        return 2
    if area <= 400:
        return 3
    return 4


class OpenSkyClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        http: httpx.Client | None = None,
        timeout: float = 30,
    ):
        self._id = client_id
        self._secret = client_secret
        self._http = http or httpx.Client(timeout=timeout)
        self._token: str | None = None
        self._token_until = 0.0
        self.remaining: int | None = None
        """Credits left today, from the last X-Rate-Limit-Remaining header."""

    def _bearer(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        response = self._http.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": self._id,
                "client_secret": self._secret,
            },
        )
        if response.status_code >= 400:
            raise ProviderError(
                f"OpenSky token refused ({response.status_code}); check OPENSKY_CLIENT_ID/SECRET"
            )
        body = response.json()
        self._token = body["access_token"]
        # Renew a little before it expires (tokens last 30 min).
        self._token_until = time.monotonic() + max(int(body.get("expires_in", 1800)) - 120, 60)
        return self._token

    def _get_states(self, params: dict) -> httpx.Response:
        try:
            return self._http.get(
                f"{API_URL}/states/all",
                params=params,
                headers={"Authorization": f"Bearer {self._bearer()}"},
            )
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"OpenSky: {exc}") from exc

    def states(self, bbox: tuple[float, float, float, float]) -> list[list]:
        lamin, lomin, lamax, lomax = bbox
        params = {"lamin": lamin, "lomin": lomin, "lamax": lamax, "lomax": lomax}
        response = self._get_states(params)
        if response.status_code == 401:
            # Token expired early: get a new one and retry once (per the OpenSky docs).
            self._token = None
            response = self._get_states(params)
        if response.status_code == 401:
            self._token = None
            raise ProviderError("OpenSky: token expired or refused (401)")
        if response.status_code == 429:
            self.remaining = 0
            retry = response.headers.get("X-Rate-Limit-Retry-After-Seconds")
            raise ProviderRateLimitedError(
                "OpenSky: daily credits used up",
                float(retry) if retry and retry.isdigit() else None,
            )
        if response.status_code >= 400:
            raise ProviderUnavailableError(f"OpenSky: error {response.status_code}")
        remaining = response.headers.get("X-Rate-Limit-Remaining")
        if remaining is not None and remaining.lstrip("-").isdigit():
            self.remaining = int(remaining)
            logger.info("OpenSky credits left today: %s", remaining)
        return response.json().get("states") or []


def positions_by_callsign(states: list[list], prefixes: list[str]) -> dict[str, FlightPosition]:
    """Latest position per callsign, only for callsigns starting with one of ``prefixes``."""
    out: dict[str, FlightPosition] = {}
    for s in states:
        callsign = (s[1] or "").strip().upper()
        if not callsign or not any(callsign.startswith(p) for p in prefixes):
            continue
        when = s[3] or s[4]
        if s[5] is None or s[6] is None or not when:
            continue
        on_ground = bool(s[8])
        alt_m = s[7] if s[7] is not None else s[13]
        if on_ground:
            altitude_ft = 0
        elif alt_m is not None:
            altitude_ft = round(alt_m * M_TO_FT)
        else:
            altitude_ft = None
        speed = s[9]
        vrate = s[11]
        out[callsign] = FlightPosition(
            observed_at=datetime.fromtimestamp(when, UTC),
            latitude=s[6],
            longitude=s[5],
            altitude_ft=altitude_ft,
            ground_speed_kt=max(round(speed * MS_TO_KT), 0) if speed is not None else None,
            heading_deg=round(s[10]) % 360 if s[10] is not None else None,
            vertical_rate_fpm=round(vrate * MS_TO_FPM) if vrate is not None else None,
            on_ground=on_ground,
        )
    return out
