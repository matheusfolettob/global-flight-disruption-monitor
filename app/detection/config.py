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

    post_landing_window_minutes: int = 30
    stale_after_minutes: int = 180
