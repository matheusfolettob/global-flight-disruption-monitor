"""Motor de detecção rodando os cenários do simulador ponta a ponta."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from app.detection.engine import evaluate, expire_stale
from app.domain.enums import ClosureReason, EventState, EventType, ValueSource
from app.domain.models import FlightEvent
from app.providers.simulator.airports import AIRPORTS
from app.providers.simulator.provider import SimulatorProvider
from app.providers.simulator.scenario import Scenario
from app.providers.simulator.scenarios import (
    CANDIDATE_CHANGE,
    DIVERSION,
    HOLDING,
    LATE_CONFIRMATION,
    NORMAL,
    RETURN_TO_ORIGIN,
    TECHNICAL_STOP,
)

ANCHOR = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
WINDOW = 30


@dataclass
class Step:
    t: float
    event: FlightEvent | None
    reasons: tuple[str, ...]


def run(scenario: Scenario, step_min: float = 1) -> list[Step]:
    """Avalia o cenário a cada ``step_min`` minutos, como o worker faria."""
    sim = SimulatorProvider(anchor=ANCHOR, scenarios=(scenario,))
    event = None
    steps = []
    t = -scenario.visible_before_min
    end = scenario.landing_t_min + scenario.visible_after_min
    while t <= end:
        now = ANCHOR + timedelta(minutes=t)
        snapshots = sim.fetch_snapshots(now)
        if snapshots:
            track = sim.fetch_track(scenario.external_id, now) if t >= 0 else []
            result = evaluate(snapshots[0], track, AIRPORTS, event, now, WINDOW)
            event = result.event
            steps.append(Step(t, event, result.reasons))
        t += step_min
    return steps


def first(steps: list[Step], predicate) -> Step | None:
    return next((s for s in steps if s.event is not None and predicate(s.event)), None)


def at(t_min: float) -> datetime:
    return ANCHOR + timedelta(minutes=t_min)


@pytest.mark.parametrize("scenario", [NORMAL, HOLDING], ids=lambda s: s.name)
def test_no_event_without_diversion(scenario):
    steps = run(scenario)
    assert all(s.event is None for s in steps), [s for s in steps if s.event][:1]


def test_diversion_confirmed_by_provider_lands_and_closes():
    steps = run(DIVERSION)
    confirmed = first(steps, lambda e: e.state == EventState.CONFIRMED)
    assert confirmed.t == DIVERSION.expected["provider_signal_t_min"]
    assert confirmed.event.candidate_airport_icao == "LEGE"
    assert confirmed.event.candidate_airport_source == ValueSource.OBSERVED
    assert confirmed.event.type == EventType.DIVERSION

    landed = first(steps, lambda e: e.state == EventState.LANDED)
    assert landed.event.actual_landing_icao == "LEGE"
    assert landed.event.actual_landing_at == at(50)

    closed = first(steps, lambda e: e.state == EventState.CLOSED)
    assert closed.event.closure_reason == ClosureReason.POST_LANDING_WINDOW_ELAPSED
    assert closed.event.closed_at == at(50 + WINDOW)
    assert closed.t == 50 + WINDOW


def test_return_to_origin_inferred_before_provider():
    steps = run(RETURN_TO_ORIGIN)
    possible = first(steps, lambda e: e.state == EventState.POSSIBLE)
    assert possible is not None
    assert possible.t < RETURN_TO_ORIGIN.expected["provider_signal_t_min"]
    assert possible.event.type == EventType.RETURN_TO_ORIGIN
    assert possible.event.candidate_airport_icao == "LEBL"
    assert possible.event.candidate_airport_source == ValueSource.INFERRED
    assert 0 < possible.event.confidence < 1

    confirmed = first(steps, lambda e: e.state == EventState.CONFIRMED)
    assert confirmed.t == RETURN_TO_ORIGIN.expected["provider_signal_t_min"]
    # O primeiro sinal do provedor fica registrado para medir a latência.
    assert confirmed.event.provider_signal_observed_at == at(confirmed.t)
    assert confirmed.event.detected_at == at(possible.t)
    assert steps[-1].event.state == EventState.CLOSED


def test_candidate_change_ends_at_bilbao():
    steps = run(CANDIDATE_CHANGE)
    candidates = [s.event.candidate_airport_icao for s in steps if s.event is not None]
    assert candidates, "nenhum evento detectado"
    # Primeiro infere Zaragoza, depois troca para Bilbao; continua sendo a mesma ocorrência.
    assert candidates[0] == CANDIDATE_CHANGE.expected["intermediate_candidate"]
    assert candidates[-1] == "LEBB"
    switch = next(s for s in steps if s.event and s.event.candidate_airport_icao == "LEBB")
    assert switch.t < CANDIDATE_CHANGE.expected["provider_signal_t_min"]
    assert any("candidate changed" in r for r in switch.reasons)
    possible = first(steps, lambda e: e.state == EventState.POSSIBLE)
    assert possible.t < CANDIDATE_CHANGE.expected["provider_signal_t_min"]
    final = steps[-1].event
    assert final.actual_landing_icao == "LEBB"
    assert final.actual_landing_source == ValueSource.OBSERVED


def test_late_confirmation_detected_by_trajectory_and_closes_on_real_landing():
    steps = run(LATE_CONFIRMATION)
    landing_t = LATE_CONFIRMATION.expected["landing_t_min"]
    signal_t = LATE_CONFIRMATION.expected["provider_signal_t_min"]

    possible = first(steps, lambda e: e.state == EventState.POSSIBLE)
    assert possible is not None and possible.t < landing_t
    assert possible.event.candidate_airport_icao == "LERS"
    assert possible.event.candidate_airport_source == ValueSource.INFERRED

    # D9: no solo em Reus pelas posições já confirma a diversão; D15: sem horário de pouso
    # enquanto o provedor não informar.
    confirmed = first(steps, lambda e: e.state == EventState.CONFIRMED)
    assert landing_t <= confirmed.t < signal_t
    assert confirmed.event.candidate_airport_icao == "LERS"
    assert confirmed.event.candidate_airport_source == ValueSource.OBSERVED
    assert confirmed.event.actual_landing_at is None
    assert confirmed.event.provider_signal_observed_at is None
    assert any(e.kind.value == "approach_to_airport" for e in confirmed.event.evidence)

    # O provedor informa o pouso depois; o evento passa a 'landed' com o horário real.
    at_signal = next(s for s in steps if s.t == signal_t)
    assert at_signal.event.state == EventState.LANDED
    assert at_signal.event.candidate_airport_source == ValueSource.OBSERVED
    assert at_signal.event.confirmed_at == at(confirmed.t)
    assert at_signal.event.actual_landing_at == at(landing_t)
    assert at_signal.event.actual_landing_source == ValueSource.OBSERVED
    assert at_signal.event.provider_signal_observed_at == at(signal_t)

    # Fecha em pouso real + 30, mesmo o provedor só confirmando em t=76.
    closed = first(steps, lambda e: e.state == EventState.CLOSED)
    assert closed.event.closed_at == at(landing_t + WINDOW)
    assert closed.event.closure_reason == ClosureReason.POST_LANDING_WINDOW_ELAPSED


def test_landing_never_reported_closes_after_timeout():
    """D16: sem pouso informado, encerra 3 h após o último dado."""
    steps = run(LATE_CONFIRMATION)
    possible = next(s for s in steps if s.t == 60).event
    last_data = at(60)
    assert not expire_stale(possible, last_data, at(60 + 179), 180).changed
    result = expire_stale(possible, last_data, at(60 + 180), 180)
    assert result.event.state == EventState.CLOSED
    assert result.event.closure_reason == ClosureReason.NO_LANDING_REPORTED
    assert result.event.closed_at == at(240)


def test_expire_stale_ignores_landed_events():
    landed = first(run(DIVERSION), lambda e: e.state == EventState.LANDED).event
    assert not expire_stale(landed, at(50), at(500), 180).changed


@pytest.mark.parametrize("step_min", [1, 15])
def test_technical_stop_that_continues_to_destination_is_dismissed(step_min):
    """Q7: pousou fora do plano e depois seguiu ao destino planejado; não conta."""
    steps = run(TECHNICAL_STOP, step_min=step_min)
    confirmed = first(steps, lambda e: e.state == EventState.CONFIRMED)
    assert confirmed is not None
    assert confirmed.event.candidate_airport_icao == "LERS"
    final = steps[-1].event
    assert final.state == EventState.CLOSED
    assert final.closure_reason == ClosureReason.DISMISSED
    assert final.actual_landing_icao is None
    assert final.closed_at >= at(TECHNICAL_STOP.expected["landing_t_min"])


@pytest.mark.parametrize(
    "scenario",
    [DIVERSION, RETURN_TO_ORIGIN, CANDIDATE_CHANGE, LATE_CONFIRMATION],
    ids=lambda s: s.name,
)
def test_fifteen_minute_polling_still_reaches_correct_outcome(scenario):
    steps = run(scenario, step_min=15)
    final = steps[-1].event
    assert final is not None
    assert final.state == EventState.CLOSED
    assert final.actual_landing_icao == scenario.expected["final_airport"]
    assert final.type == EventType(scenario.expected["event"])
    assert final.closed_at == at(scenario.expected["landing_t_min"] + WINDOW)


@pytest.mark.parametrize("scenario", [NORMAL, HOLDING], ids=lambda s: s.name)
def test_fifteen_minute_polling_no_false_positive(scenario):
    assert all(s.event is None for s in run(scenario, step_min=15))


@pytest.mark.parametrize(
    "scenario",
    [DIVERSION, RETURN_TO_ORIGIN, CANDIDATE_CHANGE, LATE_CONFIRMATION],
    ids=lambda s: s.name,
)
def test_state_never_regresses_and_single_occurrence(scenario):
    order = [EventState.POSSIBLE, EventState.CONFIRMED, EventState.LANDED, EventState.CLOSED]
    states = [s.event.state for s in run(scenario) if s.event is not None]
    ranks = [order.index(s) for s in states]
    assert ranks == sorted(ranks)
    seqs = {s.event.occurrence_seq for s in run(scenario) if s.event is not None}
    assert seqs == {1}


def test_reprocessing_same_input_is_idempotent():
    sim = SimulatorProvider(anchor=ANCHOR, scenarios=(DIVERSION,))
    now = at(46)
    snap = sim.fetch_snapshots(now)[0]
    track = sim.fetch_track(DIVERSION.external_id, now)
    first_pass = evaluate(snap, track, AIRPORTS, None, now, WINDOW).event
    again = evaluate(snap, track, AIRPORTS, first_pass, now, WINDOW)
    assert not again.changed
    assert again.event == first_pass


def test_inferred_hypothesis_dismissed_when_landing_at_planned_destination():
    sim = SimulatorProvider(anchor=ANCHOR, scenarios=(NORMAL,))
    now = at(55)
    snap = sim.fetch_snapshots(now)[0]
    track = sim.fetch_track(NORMAL.external_id, now)
    hypothesis = FlightEvent(
        flight_key=snap.key,
        type=EventType.DIVERSION,
        state=EventState.POSSIBLE,
        planned_destination_icao="SBRJ",
        candidate_airport_icao="LEGE",
        candidate_airport_source=ValueSource.INFERRED,
        detected_at=at(40),
    )
    result = evaluate(snap, track, AIRPORTS, hypothesis, now, WINDOW)
    assert result.event.state == EventState.CLOSED
    assert result.event.closure_reason == ClosureReason.DISMISSED
