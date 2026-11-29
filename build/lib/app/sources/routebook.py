"""Route book: planned routes by callsign from the Virtual Radar Server standing data.

The same data adsb.lol uses, published as one file (routes.csv.gz, a few MB, refreshed
daily). Downloaded once a day and looked up locally: no call per flight, no quota.
The adsb.lol routeset API answered 201 with an empty body on 2026-11-29, so it is not used.

File columns: Callsign, Code, Number, AirlineCode, AirportCodes
    VLG48QJ,VLG,48QJ,VLG,LIMC-LEBL
    VLG3QK,VLG,3QK,VLG,LEBL-GCLP
Multi-stop routes list every airport (A-B-C); the leg is picked from the aircraft's position.
"""

import csv
import gzip
import io
from dataclasses import dataclass

import httpx

from app.detection.geo import distance_nm
from app.sources.models import Airport, Route

SOURCE = "routebook"
ROUTES_URL = "https://vrs-standing-data.adsb.lol/routes.csv.gz"
PLAUSIBLE_DETOUR_NM = 150
"""Off the leg by more than this (extra distance via the aircraft) = not plausible."""


@dataclass(frozen=True)
class RouteRow:
    callsign: str
    airline_icao: str | None
    number: str | None
    airports: tuple[str, ...]


def parse(text: str, airlines: list[str] | None = None) -> dict[str, RouteRow]:
    """Rows of the routes file, only for callsigns of ``airlines`` when given."""
    prefixes = tuple(a.upper() for a in airlines or [])
    out: dict[str, RouteRow] = {}
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        if len(row) < 5 or row[0] == "Callsign":
            continue
        callsign = row[0].strip().upper()
        if prefixes and not callsign.startswith(prefixes):
            continue
        codes = tuple(c for c in row[4].strip().upper().split("-") if len(c) == 4)
        if len(codes) < 2:
            continue
        out[callsign] = RouteRow(callsign, row[3].strip().upper() or None,
                                 row[2].strip().upper() or None, codes)  # fmt: skip
    return out


def download(url: str = ROUTES_URL, timeout: float = 120) -> str:
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    data = response.content
    return gzip.decompress(data).decode("utf-8") if data[:2] == b"\x1f\x8b" else response.text


def _detour(lat, lon, a: Airport, b: Airport) -> float | None:
    if None in (a.latitude, b.latitude):
        return None
    leg = distance_nm(a.latitude, a.longitude, b.latitude, b.longitude)
    via = distance_nm(a.latitude, a.longitude, lat, lon) + distance_nm(
        lat, lon, b.latitude, b.longitude
    )
    return via - leg


class RouteBook:
    def __init__(self, rows: dict[str, RouteRow], airports: dict[str, Airport]):
        self.rows = rows
        self.airports = airports

    def __len__(self) -> int:
        return len(self.rows)

    def _airport(self, icao: str) -> Airport:
        return self.airports.get(icao) or Airport(icao)

    def lookup(self, callsign: str, lat: float | None = None, lon: float | None = None):
        """The leg the aircraft is most likely on; None when the callsign is unknown.

        ``plausible`` is None when the airports have no coordinates or no position is given.
        """
        row = self.rows.get(callsign.upper())
        if row is None:
            return None
        legs = [(self._airport(a), self._airport(b)) for a, b in zip(row.airports, row.airports[1:],
                                                                      strict=False)]  # fmt: skip
        best, best_detour = legs[0], None
        if lat is not None and lon is not None:
            for a, b in legs:
                d = _detour(lat, lon, a, b)
                if d is not None and (best_detour is None or d < best_detour):
                    best, best_detour = (a, b), d
        origin, destination = best
        stops = tuple(self._airport(c) for c in row.airports[1:-1])
        return Route(
            callsign=row.callsign,
            source=SOURCE,
            origin=origin,
            destination=destination,
            stops=stops,
            airline_icao=row.airline_icao,
            flight_number=f"{row.airline_icao}{row.number}"
            if row.airline_icao and row.number
            else None,
            plausible=None if best_detour is None else best_detour <= PLAUSIBLE_DETOUR_NM,
        )

    def routes(self, planes: list[tuple[str, float, float]]) -> dict[str, Route]:
        """Same shape as the old adsb.lol call: (callsign, lat, lon) -> route."""
        out = {}
        for callsign, lat, lon in planes:
            route = self.lookup(callsign, lat, lon)
            if route is not None:
                out[route.callsign] = route
        return out
