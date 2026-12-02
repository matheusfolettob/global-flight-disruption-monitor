"""Clues: does a flight seen every 15 minutes deserve the 2-minute watch? (B20)

The snapshot gives one position per flight every 15 minutes, too sparse for the trajectory
rule of ``engine.evaluate`` (four positions in eight minutes). ``find`` compares the latest
position with the previous one and the planned route, and names what looks wrong:

    emergency  squawk 7700, 7600 or 7500
    low        below 10,000 ft far from both ends of the route
    receding   farther from the planned destination than 15 minutes ago
    off_track  flying well away from the bearing to the destination, far from it
    holding    airborne near the destination in two snapshots in a row

None of these is an alert. A clue only puts the flight on the watch, where the engine sees a
position every 2 minutes and decides (the engine's own holding rule, B27, may open a possible
alert from the same two snapshots).
"""

from dataclasses import dataclass
from datetime import timedelta

from app.detection.config import ClueConfig
from app.detection.geo import angle_diff, bearing_deg, distance_nm
from app.sources.models import AircraftState, Airport

DEFAULT = ClueConfig()


@dataclass(frozen=True)
class Clue:
    kind: str
    detail: str


def find(
    latest: AircraftState,
    previous: AircraftState | None,
    origin: Airport | None,
    destination: Airport | None,
    cfg: ClueConfig = DEFAULT,
) -> list[Clue]:
    clues: list[Clue] = []
    if latest.emergency_squawk:
        clues.append(Clue("emergency", f"squawk {latest.squawk}"))
    if latest.on_ground or destination is None or destination.latitude is None:
        return clues

    to_dest = distance_nm(latest.latitude, latest.longitude, destination.latitude,
                          destination.longitude)  # fmt: skip
    from_origin = (
        distance_nm(latest.latitude, latest.longitude, origin.latitude, origin.longitude)
        if origin is not None and origin.latitude is not None
        else None
    )
    departing = from_origin is not None and from_origin < cfg.departure_nm
    if departing:
        return clues

    alt = latest.altitude_ft
    if alt is not None and alt < cfg.low_ft and to_dest > cfg.low_min_nm:
        clues.append(Clue("low", f"{alt:,} ft, {to_dest:.0f} nm from the destination"))

    usable = (
        previous is not None
        and not previous.on_ground
        and timedelta(minutes=cfg.min_gap_minutes)
        <= latest.observed_at - previous.observed_at
        <= timedelta(minutes=cfg.max_gap_minutes)
    )
    if not usable:
        return clues

    before = distance_nm(previous.latitude, previous.longitude, destination.latitude,
                         destination.longitude)  # fmt: skip
    if to_dest - before >= cfg.receding_nm:
        clues.append(Clue("receding", f"{before:.0f} → {to_dest:.0f} nm from the destination"))

    if to_dest > cfg.off_track_min_nm:
        track = bearing_deg(previous.latitude, previous.longitude, latest.latitude,
                            latest.longitude)  # fmt: skip
        wanted = bearing_deg(latest.latitude, latest.longitude, destination.latitude,
                             destination.longitude)  # fmt: skip
        off = angle_diff(track, wanted)
        if off >= cfg.off_track_deg:
            clues.append(Clue("off_track", f"track {track:.0f}°, destination at {wanted:.0f}°"))

    if to_dest <= cfg.holding_nm and before <= cfg.holding_nm:
        clues.append(Clue("holding", f"near the destination for 15+ min ({to_dest:.0f} nm)"))
    return clues
