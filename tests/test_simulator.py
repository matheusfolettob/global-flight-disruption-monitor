from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.domain.models import FlightSnapshot
from app.providers.registry import build_provider
from app.providers.simulator.airports import AIRPORTS
from app.providers.simulator.provider import SimulatorProvider
from app.providers.simulator.scenario import distance_nm
from app.providers.simulator.scenarios import (
    CANDIDATE_CHANGE,
    DEFAULT_SCENARIOS,
    DIVERSION,
    HOLDING,
    LATE_CONFIRMATION,
    NORMAL,
    RETURN_TO_ORIGIN,
)

ANCHOR = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)


@pytest.fixture
def sim() -> SimulatorProvider:
    return SimulatorProvider(anchor=ANCHOR)


def at(t_min: float) -> datetime:
    return ANCHOR + timedelta(minutes=t_min)


def snapshot_of(sim: SimulatorProvider, scenario, t_min: float) -> FlightSnapshot | None:
    for s in sim.fetch_snapshots(at(t_min)):
        if s.external_ref.external_id == scenario.external_id:
            return s
    return None


def distance_to(snapshot: FlightSnapshot, icao: str) -> float:
    a = AIRPORTS[icao]
    p = snapshot.position
    return distance_nm(p.latitude, p.longitude, a.latitude, a.longitude)


def test_scenarios_are_consistent():
    names = [s.name for s in DEFAULT_SCENARIOS]
    assert len(names) == len(set(names))
    for s in DEFAULT_SCENARIOS:
        times = [w.t_min for w in s.waypoints]
        assert times == sorted(times), s.name
        assert len(set(times)) == len(times), s.name
        assert s.origin_icao in AIRPORTS and s.planned_destination_icao in AIRPORTS
        assert s.waypoints[0].altitude_ft == 0 and s.waypoints[-1].altitude_ft == 0


def test_visibility_window(sim):
    assert snapshot_of(sim, NORMAL, -31) is None
    assert snapshot_of(sim, NORMAL, -30) is not None
    assert snapshot_of(sim, NORMAL, NORMAL.landing_t_min + 60) is not None
    assert snapshot_of(sim, NORMAL, NORMAL.landing_t_min + 61) is None


def test_before_departure_has_no_position(sim):
    s = snapshot_of(sim, NORMAL, -10)
    assert s.position is None
    assert s.provider_status_raw == "scheduled"
    assert s.actual_departure_at is None


def test_snapshots_are_canonical_and_utc(sim):
    for s in sim.fetch_snapshots(at(20)):
        assert s.observed_at.utcoffset() == timedelta(0)
        assert s.external_ref.provider == "simulator"
        assert s.position is not None and not s.position.on_ground


def test_deterministic(sim):
    other = SimulatorProvider(anchor=ANCHOR)
    assert sim.fetch_snapshots(at(37)) == other.fetch_snapshots(at(37))


def test_normal_route_lands_at_planned_destination(sim):
    s = snapshot_of(sim, NORMAL, NORMAL.landing_t_min + 5)
    assert s.provider_reports_diversion is False
    assert s.actual_arrival_icao == "LEBL"
    assert s.position.on_ground
    assert distance_to(s, "LEBL") < 1


def test_holding_returns_to_destination_without_provider_signal(sim):
    mid_holding = snapshot_of(sim, HOLDING, 40)
    assert mid_holding.position.altitude_ft == 12000
    end = snapshot_of(sim, HOLDING, HOLDING.landing_t_min + 5)
    assert end.provider_reports_diversion is False
    assert end.actual_arrival_icao == "LEBL"


def test_diversion_provider_signal_during_flight(sim):
    before = snapshot_of(sim, DIVERSION, 43)
    after = snapshot_of(sim, DIVERSION, 45)
    assert before.provider_reports_diversion is False
    assert before.reported_destination_icao == "LEBL"
    assert after.provider_reports_diversion is True
    assert after.reported_destination_icao == "LEGE"
    assert not after.position.on_ground
    landed = snapshot_of(sim, DIVERSION, 55)
    assert landed.actual_arrival_icao == "LEGE"
    assert landed.actual_arrival_at == at(50)
    assert distance_to(landed, "LEGE") < 1


def test_return_to_origin_turns_back(sim):
    outbound = snapshot_of(sim, RETURN_TO_ORIGIN, 20)
    inbound = snapshot_of(sim, RETURN_TO_ORIGIN, 35)
    assert distance_to(inbound, "LEBL") < distance_to(outbound, "LEBL")
    landed = snapshot_of(sim, RETURN_TO_ORIGIN, 50)
    assert landed.reported_destination_icao == "LEBL"
    assert landed.actual_arrival_icao == "LEBL"


def test_candidate_change_heads_to_zaragoza_then_bilbao(sim):
    turn = snapshot_of(sim, CANDIDATE_CHANGE, 40)
    toward_zaz = snapshot_of(sim, CANDIDATE_CHANGE, 55)
    toward_bio = snapshot_of(sim, CANDIDATE_CHANGE, 75)
    assert distance_to(toward_zaz, "LEBL") > distance_to(turn, "LEBL")
    assert distance_to(toward_zaz, "LEZG") < distance_to(turn, "LEZG")
    assert distance_to(toward_bio, "LEBB") < distance_to(toward_zaz, "LEBB")
    assert snapshot_of(sim, CANDIDATE_CHANGE, 86).reported_destination_icao == "LEBB"
    assert snapshot_of(sim, CANDIDATE_CHANGE, 105).actual_arrival_icao == "LEBB"


def test_late_confirmation_only_after_landing(sim):
    landing = LATE_CONFIRMATION.landing_t_min
    on_ground_unflagged = snapshot_of(sim, LATE_CONFIRMATION, landing + 10)
    assert on_ground_unflagged.position.on_ground
    assert on_ground_unflagged.provider_reports_diversion is False
    assert on_ground_unflagged.reported_destination_icao == "LEBL"
    assert distance_to(on_ground_unflagged, "LERS") < 1
    flagged = snapshot_of(sim, LATE_CONFIRMATION, 77)
    assert flagged.provider_reports_diversion is True
    # O horário real do pouso vem correto mesmo chegando atrasado.
    assert flagged.actual_arrival_at == at(landing)


def test_track_is_sampled_every_minute_until_now(sim):
    track = sim.fetch_track(DIVERSION.external_id, at(10.5))
    assert len(track) == 11
    assert track[0].on_ground and not track[-1].on_ground
    full = sim.fetch_track(DIVERSION.external_id, at(500))
    assert len(full) == DIVERSION.landing_t_min + 1


def test_flight_plan_only_when_scenario_has_one(sim):
    plan = sim.fetch_flight_plan(NORMAL.external_id, at(0))
    assert plan.filed_alternates_icao == ("LERS",)
    assert sim.fetch_flight_plan(HOLDING.external_id, at(0)) is None


def test_registry_builds_simulator():
    provider = build_provider(Settings(_env_file=None, simulator_anchor=ANCHOR))
    assert isinstance(provider, SimulatorProvider) and provider.anchor == ANCHOR


def test_registry_rejects_unknown_provider():
    with pytest.raises(ValueError):
        build_provider(Settings(_env_file=None, provider="aeroapi"))


def test_registry_requires_fr24_token():
    with pytest.raises(ValueError, match="FR24_API_TOKEN"):
        build_provider(Settings(_env_file=None, provider="flightradar24"))
    provider = build_provider(
        Settings(_env_file=None, provider="flightradar24", fr24_api_token="x", fr24_env="sandbox")
    )
    assert provider.code == "flightradar24"
    assert provider.client.prefix == "/api"


def test_registry_demo_head_start_moves_anchor_back():
    provider = build_provider(
        Settings(_env_file=None, simulator_anchor=ANCHOR, simulator_head_start_minutes=20)
    )
    assert provider.anchor == ANCHOR - timedelta(minutes=20)
