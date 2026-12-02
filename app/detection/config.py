"""Detection thresholds. Provisional: tuned on hand-built tracks, to be tuned on real data."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DetectionConfig:
    trend_window_minutes: int = 8
    """Recent airborne positions used to judge the trend (positions arrive every ~2 min)."""

    min_trend_points: int = 4
    min_receding_nm: float = 4.0
    """How much the distance to the planned destination must grow inside the window."""

    min_distance_from_origin_nm: float = 40.0
    """Ignore departures: standard departure routes can point away from the destination."""

    candidate_max_distance_nm: float = 200.0
    candidate_max_bearing_offset_deg: float = 35.0
    """Largest gap between the aircraft's track and the bearing to a candidate airport."""

    ground_radius_nm: float = 3.0
    """On the ground within this distance of an airport = at that airport."""

    base_confidence: float = 0.5
    max_inferred_confidence: float = 0.85
    emergency_bonus: float = 0.1

    holding_radius_nm: float = 40.0
    """Holding, circling and go-arounds count this close to the planned destination."""
    holding_window_minutes: int = 12
    holding_turn_deg: float = 300.0
    """Circling: the track turned at least this much in the window, without getting closer."""
    holding_closer_nm: float = 5.0
    holding_stay_minutes: int = 15
    """Airborne near the destination at least this long (two snapshots in a row)."""
    go_around_nm: float = 8.0
    go_around_low_ft: int = 2500
    go_around_climb_ft: int = 1500
    holding_confidence: float = 0.4
    go_around_confidence: float = 0.5

    post_landing_window_minutes: int = 30
    stale_after_minutes: int = 180


@dataclass(frozen=True)
class ClueConfig:
    """When a flight seen every 15 minutes deserves the 2-minute watch (B20). Provisional."""

    max_gap_minutes: int = 40
    """The previous position only counts if it is at most this old (two snapshots and a bit)."""
    departure_nm: float = 40.0
    """Closer than this to the origin: still departing, nothing is judged."""
    receding_nm: float = 5.0
    """Distance to the planned destination grew by at least this between two positions."""
    off_track_deg: float = 60.0
    """Track this far from the bearing to the destination..."""
    off_track_min_nm: float = 60.0
    """...while still this far from it (holdings and approaches turn a lot closer in)."""
    low_ft: int = 10000
    low_min_nm: float = 60.0
    """Below ``low_ft`` while this far from the destination (and away from the origin)."""
    holding_nm: float = 40.0
    """Airborne within this of the destination in two snapshots in a row: holding or a go-around."""
    min_gap_minutes: int = 10
    """Two positions closer in time than this say little about where the flight is going."""
