"""When a listed flight should be in the air, from FR24's times and the route length.

FR24 gives the takeoff only if the flight had taken off when it was listed, and the landing
only for flights looked up again. FR24's ``first_seen`` can be hours before the takeoff (the
transponder is on at the gate). So the airborne window is estimated:

    from   FR24's takeoff, else the first time Wingbits saw it airborne, else first seen +
           15 min (taxi)
    until  landing if known; otherwise from + great-circle distance at 430 kt + 20 min,
           and never after Wingbits saw the aircraft on the ground at an airport

While neither FR24 nor Wingbits has seen it take off, the snapshot keeps looking for it up to
3 hours after it was first seen (``maybe_airborne``).

It decides which flights the snapshot looks for and which snapshots count in each flight's
coverage. An estimate: the closure (B21) settles what really happened.
"""

from datetime import datetime, timedelta

from app.detection.geo import distance_nm
from app.sources.models import Airport
from app.storage.repo import utc
from app.storage.tables import FlightRow

TAXI = timedelta(minutes=15)
CRUISE_KT = 430
EXTRA = timedelta(minutes=20)
UNKNOWN_ROUTE = timedelta(hours=4)
GATE_WAIT = timedelta(hours=3)
"""How long a flight first seen at the gate may wait before it takes off."""


def block(f: FlightRow, airports: dict[str, Airport]) -> timedelta:
    a, b = airports.get(f.origin_icao or ""), airports.get(f.destination_icao or "")
    if a is None or b is None:
        return UNKNOWN_ROUTE
    return timedelta(hours=distance_nm(a.latitude, a.longitude, b.latitude, b.longitude)
                     / CRUISE_KT) + EXTRA  # fmt: skip


def departed(f: FlightRow) -> datetime | None:
    return utc(f.takeoff_at) or utc(f.departed_at)


def airborne(f: FlightRow, airports: dict[str, Airport]) -> tuple[datetime, datetime]:
    start = departed(f) or utc(f.first_seen) + TAXI
    end = utc(f.landed_at) or start + block(f, airports)
    if f.arrived_at is not None:
        end = min(end, utc(f.arrived_at))
    return start, max(start, end)


def maybe_airborne(f: FlightRow, airports: dict[str, Airport], now: datetime) -> bool:
    """Worth looking for now: from first seen (it may take off any minute) to the end."""
    if f.arrived_at is not None or f.landed_at is not None:
        return False
    _, end = airborne(f, airports)
    if departed(f) is None:
        end = utc(f.first_seen) + GATE_WAIT + block(f, airports)
    return utc(f.first_seen) <= now <= end
