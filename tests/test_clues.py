"""Clues on snapshot positions 15 minutes apart (B20)."""

from app.detection.clues import find
from app.detection.geo import bearing_deg, destination
from tests.test_detection import AIRPORTS, at

MAD, BCN = AIRPORTS["LEMD"], AIRPORTS["LEBL"]


def toward(start, target, minutes, speed_kt=420):
    """Where an aircraft flying from ``start`` straight at ``target`` is after ``minutes``."""
    brg = bearing_deg(*start, target.latitude, target.longitude)
    return destination(*start, brg, speed_kt * minutes / 60)


def kinds(latest, previous, origin=MAD, dest=BCN):
    return [c.kind for c in find(latest, previous, origin, dest)]


def test_normal_cruise_has_no_clue():
    p0 = (41.0, -1.5)
    p1 = toward(p0, BCN, 15)
    assert kinds(at(*p1, 15), at(*p0, 0)) == []


def test_turning_back_is_receding_and_off_track():
    p0 = (41.62, 0.60)  # Lleida, 85 nm from Barcelona
    p1 = toward(p0, AIRPORTS["LEZG"], 6)  # turned west for 6 minutes
    assert kinds(at(*p1, 15), at(*p0, 0)) == ["receding", "off_track"]


def test_departure_is_never_judged():
    p0 = (40.5, -3.5)
    p1 = (40.55, -3.3)  # 15 nm from Madrid, any direction
    assert kinds(at(*p1, 15, alt=5000), at(*p0, 0, alt=2000)) == []


def test_low_far_from_both_ends():
    assert kinds(at(41.0, -1.5, 15, alt=8000), None) == ["low"]


def test_emergency_squawk_even_without_previous_position():
    assert kinds(at(41.0, -1.5, 15, squawk="7700"), None) == ["emergency"]


def test_holding_near_destination_in_two_snapshots():
    near = (41.45, 2.3)  # ~15 nm from Barcelona
    assert kinds(at(*near, 15, alt=7000), at(41.5, 2.4, 0, alt=8000)) == ["holding"]


def test_previous_position_too_old_or_too_recent_is_ignored():
    p0 = (41.62, 0.60)
    p1 = toward(p0, AIRPORTS["LEZG"], 6)
    old = at(*p0, 0)
    assert kinds(at(*p1, 60), old) == []  # 60 minutes apart
    assert kinds(at(*p1, 5), old) == []  # 5 minutes apart


def test_on_the_ground_only_emergency_counts():
    assert kinds(at(41.66, -1.04, 15, on_ground=True), at(41.62, 0.6, 0)) == []
