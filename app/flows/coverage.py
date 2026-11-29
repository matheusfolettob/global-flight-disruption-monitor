"""Flow 1b — Wingbits by region, next to OpenSky, and the two compared (decision B12).

OpenSky gives the whole world every cycle but has few receivers in Brazil (nothing south of
Vacaria on 2026-11-29). Wingbits sees more there: on 2026-11-29, in the South and Southeast,
it saw 80 aircraft OpenSky did not; OpenSky saw 36 Wingbits did not; 117 were seen by both,
0.1 nm and under 1 s apart, same altitude and callsign. So both run, and each cycle records,
per region, who saw what and how far apart the two were.

Wingbits limits (tested 2026-11-29): boxes of at most 150 nm; a request takes up to 80 boxes
(100 is refused) and counts as one request, whatever its size; 30,000 requests a month.

Regions are rough boxes around Brazil's regions, each with its own interval:

    region        boxes  every   requests/day
    Sul             16    2 min  \
    Sudeste         30    2 min   > 1 request (66 boxes): 720
    Centro-Oeste    20    2 min  /
    Nordeste        36   20 min    72
    Norte           77   20 min    72
                                  ----  864/day, about 26,000 a month

``WINGBITS_REGIONS`` changes the intervals (0 turns a region off). When the month's pace
would pass the plan, the intervals stretch on their own (``pace``).
"""

import logging
import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.detection.geo import distance_nm
from app.sources.convert import callsign_matches
from app.sources.http import SourceError
from app.sources.models import AircraftState
from app.sources.wingbits import split_area

logger = logging.getLogger(__name__)

MAX_BOX_NM = 150
MAX_BOXES_PER_REQUEST = 80


@dataclass(frozen=True)
class Region:
    name: str
    bbox: tuple[float, float, float, float]  # lamin, lomin, lamax, lomax
    every_minutes: int

    def contains(self, lat: float, lon: float) -> bool:
        lamin, lomin, lamax, lomax = self.bbox
        return lamin <= lat < lamax and lomin <= lon < lomax

    @property
    def boxes(self) -> list[dict]:
        out = split_area(self.bbox, MAX_BOX_NM)
        for b in out:
            b["alias"] = f"{self.name}:{b['alias']}"
        return out


REGIONS = (
    Region("Sul", (-34, -58, -25, -47), 2),
    Region("Sudeste", (-25, -53, -14, -39), 2),
    Region("Centro-Oeste", (-24, -62, -12, -53), 2),
    Region("Nordeste", (-14, -48, -1, -34), 20),
    Region("Norte", (-12, -74, 5, -48), 20),
)


def regions_from(setting: str) -> tuple[Region, ...]:
    """'Sul:2,Nordeste:0,...' overrides the default intervals (0 = off)."""
    minutes = {}
    for part in (setting or "").split(","):
        if ":" in part:
            name, value = part.split(":", 1)
            minutes[name.strip().lower()] = int(value)
    return tuple(
        Region(r.name, r.bbox, minutes.get(r.name.lower(), r.every_minutes)) for r in REGIONS
    )


def region_of(lat: float, lon: float, regions=REGIONS) -> str | None:
    return next((r.name for r in regions if r.contains(lat, lon)), None)


def requests_per_day(regions) -> float:
    """Requests a day with these intervals (regions due together share a request)."""
    total = 0.0
    by_interval: dict[int, int] = {}
    for r in regions:
        if r.every_minutes > 0:
            by_interval[r.every_minutes] = by_interval.get(r.every_minutes, 0) + len(r.boxes)
    for minutes, boxes in by_interval.items():
        total += math.ceil(boxes / MAX_BOXES_PER_REQUEST) * 24 * 60 / minutes
    return total


def pace(used: float, limit: float, now: datetime) -> float:
    """1.0 when the month is on track; above 1 the intervals are stretched by that factor."""
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    elapsed = max((now - start) / (nxt - start), 1 / 720)
    expected = limit * elapsed
    return max(1.0, used / expected) if expected else 1.0


@dataclass
class RegionStats:
    only_opensky: int = 0
    only_wingbits: int = 0
    both: int = 0
    monitored_only_opensky: int = 0
    monitored_only_wingbits: int = 0
    monitored_both: int = 0
    distance_nm: list[float] = field(default_factory=list)
    gap_s: list[float] = field(default_factory=list)
    altitude_ft: list[float] = field(default_factory=list)
    callsign_differs: int = 0

    def summary(self) -> dict:
        med = lambda xs: round(statistics.median(xs), 2) if xs else None  # noqa: E731
        return {
            "only_opensky": self.only_opensky,
            "only_wingbits": self.only_wingbits,
            "both": self.both,
            "monitored_only_opensky": self.monitored_only_opensky,
            "monitored_only_wingbits": self.monitored_only_wingbits,
            "monitored_both": self.monitored_both,
            "median_distance_nm": med(self.distance_nm),
            "median_gap_s": med(self.gap_s),
            "median_altitude_diff_ft": med(self.altitude_ft),
            "callsign_differs": self.callsign_differs,
        }


@dataclass
class WingbitsPass:
    states: list[AircraftState] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)
    requests: int = 0
    error: str | None = None


def due(regions, last_run: dict[str, datetime], now: datetime, stretch: float = 1.0):
    return [
        r
        for r in regions
        if r.every_minutes > 0
        and (
            r.name not in last_run
            # a few seconds of slack: cycles are 2 min apart but not to the second
            or now - last_run[r.name] >= timedelta(minutes=r.every_minutes * stretch, seconds=-20)
        )
    ]


def fetch_wingbits(wingbits, regions) -> WingbitsPass:
    """One request per 80 boxes, all due regions together."""
    result = WingbitsPass(regions=[r.name for r in regions])
    boxes = [b for r in regions for b in r.boxes]
    latest: dict[str, AircraftState] = {}
    try:
        for i in range(0, len(boxes), MAX_BOXES_PER_REQUEST):
            batch = wingbits.flights_batch(boxes[i : i + MAX_BOXES_PER_REQUEST])
            result.requests += 1
            for states in batch.values():
                for s in states:
                    if s.icao24 not in latest or s.observed_at > latest[s.icao24].observed_at:
                        latest[s.icao24] = s
    except SourceError as exc:
        logger.warning("wingbits regions failed: %s", exc)
        result.error = str(exc)
    result.states = list(latest.values())
    return result


def compare(
    opensky: list[AircraftState],
    wingbits: list[AircraftState],
    regions,
    airlines: list[str],
) -> dict[str, dict]:
    """Per region queried by Wingbits: who saw what, and how far apart they were."""
    os_by = {s.icao24: s for s in opensky}
    wb_by = {s.icao24: s for s in wingbits}
    stats = {r.name: RegionStats() for r in regions}
    for hexid in set(os_by) | set(wb_by):
        a, b = os_by.get(hexid), wb_by.get(hexid)
        ref = b or a
        name = region_of(ref.latitude, ref.longitude, regions)
        if name is None:
            continue
        st = stats[name]
        callsign = (b and b.callsign) or (a and a.callsign)
        monitored = callsign_matches(callsign, airlines)
        if a and b:
            st.both += 1
            st.monitored_both += monitored
            st.distance_nm.append(distance_nm(a.latitude, a.longitude, b.latitude, b.longitude))
            st.gap_s.append(abs((a.observed_at - b.observed_at).total_seconds()))
            if a.altitude_ft is not None and b.altitude_ft is not None:
                st.altitude_ft.append(abs(a.altitude_ft - b.altitude_ft))
            if a.callsign and b.callsign and a.callsign != b.callsign:
                st.callsign_differs += 1
        elif a:
            st.only_opensky += 1
            st.monitored_only_opensky += monitored
        else:
            st.only_wingbits += 1
            st.monitored_only_wingbits += monitored
    return {name: s.summary() for name, s in stats.items()}
