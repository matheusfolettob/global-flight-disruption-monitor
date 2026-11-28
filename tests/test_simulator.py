from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.domain.models import FlightSnapshot
from app.ingestion.worker import run_cycle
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
    assert s.actual_arrival_icao == "SBRJ"
    assert s.position.on_ground
    assert distance_to(s, "SBRJ") < 1


def test_holding_returns_to_destination_without_provider_signal(sim):
    mid_holding = snapshot_of(sim, HOLDING, 40)
    assert mid_holding.position.altitude_ft == 12000
    end = snapshot_of(sim, HOLDING, HOLDING.landing_t_min + 5)
    assert end.provider_reports_diversion is False
    assert end.actual_arrival_icao == "SBRJ"


def test_diversion_provider_signal_during_flight(sim):
    before = snapshot_of(sim, DIVERSION, 43)
    after = snapshot_of(sim, DIVERSION, 45)
    assert before.provider_reports_diversion is False
    assert before.reported_destination_icao == "SBRJ"
    assert after.provider_reports_diversion is True
    assert after.reported_destination_icao == "SBGL"
    assert not after.position.on_ground
    landed = snapshot_of(sim, DIVERSION, 55)
    assert landed.actual_arrival_icao == "SBGL"
    assert landed.actual_arrival_at == at(50)
    assert distance_to(landed, "SBGL") < 1


def test_return_to_origin_turns_back(sim):
    outbound = snapshot_of(sim, RETURN_TO_ORIGIN, 20)
    inbound = snapshot_of(sim, RETURN_TO_ORIGIN, 35)
    assert distance_to(inbound, "SBGR") < distance_to(outbound, "SBGR")
    landed = snapshot_of(sim, RETURN_TO_ORIGIN, 50)
    assert landed.reported_destination_icao == "SBGR"
    assert landed.actual_arrival_icao == "SBGR"


def test_candidate_change_heads_to_vcp_then_cnf(sim):
    turn = snapshot_of(sim, CANDIDATE_CHANGE, 60)
    toward_vcp = snapshot_of(sim, CANDIDATE_CHANGE, 75)
    toward_cnf = snapshot_of(sim, CANDIDATE_CHANGE, 95)
    assert distance_to(toward_vcp, "SBRJ") > distance_to(turn, "SBRJ")
    assert distance_to(toward_vcp, "SBKP") < distance_to(turn, "SBKP")
    assert distance_to(toward_cnf, "SBCF") < distance_to(toward_vcp, "SBCF")
    assert snapshot_of(sim, CANDIDATE_CHANGE, 101).reported_destination_icao == "SBCF"
    assert snapshot_of(sim, CANDIDATE_CHANGE, 125).actual_arrival_icao == "SBCF"


def test_late_confirmation_only_after_landing(sim):
    landing = LATE_CONFIRMATION.landing_t_min
    on_ground_unflagged = snapshot_of(sim, LATE_CONFIRMATION, landing + 10)
    assert on_ground_unflagged.position.on_ground
    assert on_ground_unflagged.provider_reports_diversion is False
    assert on_ground_unflagged.reported_destination_icao == "SBGR"
    assert distance_to(on_ground_unflagged, "SBKP") < 1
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
    assert plan.filed_alternates_icao == ("SBGL",)
    assert sim.fetch_flight_plan(HOLDING.external_id, at(0)) is None


def test_registry_builds_simulator():
    provider = build_provider(Settings(_env_file=None, simulator_anchor=ANCHOR))
    assert isinstance(provider, SimulatorProvider) and provider.anchor == ANCHOR


def test_registry_rejects_unknown_provider():
    with pytest.raises(ValueError):
        build_provider(Settings(_env_file=None, provider="aeroapi"))


def test_worker_cycle_counts_snapshots(sim):
    assert run_cycle(sim, now=at(20)) == len(DEFAULT_SCENARIOS)
    assert run_cycle(sim, now=at(-120)) == 0
