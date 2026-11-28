"""Ciclo de alertas no PostgreSQL: cenários ponta a ponta, idempotência e reinício.

Precisa de TEST_DATABASE_URL apontando para um banco descartável.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.alerts.cycle import CycleSettings, run_cycle
from app.domain.enums import AlertStatus, ClosureReason, EventState
from app.providers.simulator.provider import SimulatorProvider
from app.providers.simulator.scenarios import (
    CANDIDATE_CHANGE,
    DEFAULT_SCENARIOS,
    DIVERSION,
    HOLDING,
    LATE_CONFIRMATION,
    NORMAL,
    RETURN_TO_ORIGIN,
    TECHNICAL_STOP,
)
from app.repositories import models as m

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL não definido (testes de banco)"
)

ANCHOR = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
SETTINGS = CycleSettings(post_landing_window_minutes=30, stale_event_timeout_minutes=180)
TABLES = [
    "alerts",
    "event_state_changes",
    "event_evidence",
    "flight_events",
    "flight_positions",
    "flight_plans",
    "flight_snapshots",
    "provider_raw_records",
    "ingestion_runs",
    "flight_external_ids",
    "flights",
    "airports",
    "providers",
]


def at(t_min: float) -> datetime:
    return ANCHOR + timedelta(minutes=t_min)


@pytest.fixture(scope="module")
def engine():
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DATABASE_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def new_session(engine):
    """Cada chamada abre uma sessão nova, como um worker que acabou de reiniciar."""
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} CASCADE"))
    sessions = []

    def factory() -> Session:
        s = Session(bind=engine, expire_on_commit=False)
        sessions.append(s)
        return s

    yield factory
    for s in sessions:
        s.close()


def poll(new_session, provider, start: float, end: float, step: float = 15) -> None:
    t = start
    while t <= end:
        with new_session() as session:
            result = run_cycle(session, provider, at(t), SETTINGS)
            assert not result.errors, result.errors
        t += step


def events_by_flight(session: Session) -> dict[str, m.FlightEvent]:
    rows = session.execute(select(m.Flight.flight_number, m.FlightEvent).join(m.FlightEvent.flight))
    return {number: event for number, event in rows}


def counts(session: Session) -> dict[str, int]:
    return {t: session.scalar(text(f"SELECT count(*) FROM {t}")) for t in TABLES}


def test_all_scenarios_end_with_the_right_alerts(new_session):
    poll(new_session, SimulatorProvider(ANCHOR), start=-30, end=240)
    with new_session() as session:
        events = events_by_flight(session)
        assert NORMAL.flight_number not in events
        assert HOLDING.flight_number not in events

        for scenario in (DIVERSION, RETURN_TO_ORIGIN, CANDIDATE_CHANGE, LATE_CONFIRMATION):
            event = events[scenario.flight_number]
            assert event.state == EventState.CLOSED, scenario.name
            assert event.closure_reason == ClosureReason.POST_LANDING_WINDOW_ELAPSED
            landing = at(scenario.expected["landing_t_min"])
            assert event.actual_landing_at == landing
            assert event.alert.status == AlertStatus.CLOSED
            assert event.alert.closes_at == landing + timedelta(minutes=30)
            assert event.state_changes, "histórico de estado gravado"

        stop = events[TECHNICAL_STOP.flight_number]
        assert stop.closure_reason == ClosureReason.DISMISSED
        assert stop.alert.status == AlertStatus.CLOSED

        # Um evento e um alerta por voo com diversão.
        assert session.scalar(select(func.count()).select_from(m.FlightEvent)) == 5
        assert session.scalar(select(func.count()).select_from(m.Alert)) == 5


def test_alert_is_active_while_diverting(new_session):
    poll(new_session, SimulatorProvider(ANCHOR), start=-30, end=45)
    with new_session() as session:
        event = events_by_flight(session)[DIVERSION.flight_number]
        assert event.state == EventState.CONFIRMED
        assert event.alert.status == AlertStatus.ACTIVE
        assert event.alert.closes_at is None


def test_repeating_a_cycle_changes_nothing(new_session):
    provider = SimulatorProvider(ANCHOR)
    poll(new_session, provider, start=-30, end=60)
    with new_session() as session:
        before = counts(session)
    with new_session() as session:
        result = run_cycle(session, provider, at(60), SETTINGS)
    assert result.snapshots_stored == 0
    assert result.events_changed == 0
    with new_session() as session:
        after = counts(session)
    before.pop("ingestion_runs")
    after.pop("ingestion_runs")  # cada ciclo registra a própria execução
    assert after == before


def test_one_minute_and_fifteen_minute_polling_agree(new_session):
    provider = SimulatorProvider(ANCHOR, scenarios=(LATE_CONFIRMATION,))
    poll(new_session, provider, start=-30, end=150, step=1)
    with new_session() as session:
        event = events_by_flight(session)[LATE_CONFIRMATION.flight_number]
        assert event.alert.closes_at == at(LATE_CONFIRMATION.expected["landing_t_min"] + 30)
        changes = [c.to_state for c in sorted(event.state_changes, key=lambda c: c.changed_at)]
        assert changes[0] == EventState.POSSIBLE
        assert changes[-1] == EventState.CLOSED


class _GoesSilent(SimulatorProvider):
    """Provedor que para de mandar dados do voo a partir de ``silent_from``."""

    def __init__(self, anchor, scenarios, silent_from: datetime):
        super().__init__(anchor, scenarios)
        self.silent_from = silent_from

    def fetch_snapshots(self, now):
        return [] if now >= self.silent_from else super().fetch_snapshots(now)


def test_event_without_reported_landing_closes_after_three_hours(new_session):
    provider = _GoesSilent(ANCHOR, (LATE_CONFIRMATION,), silent_from=at(61))
    poll(new_session, provider, start=-30, end=60)
    with new_session() as session:
        event = events_by_flight(session)[LATE_CONFIRMATION.flight_number]
        assert event.state == EventState.CONFIRMED  # no solo em VCP, sem pouso do provedor
    poll(new_session, provider, start=75, end=240)
    with new_session() as session:
        event = events_by_flight(session)[LATE_CONFIRMATION.flight_number]
        assert event.state == EventState.CLOSED
        assert event.closure_reason == ClosureReason.NO_LANDING_REPORTED
        assert event.alert.status == AlertStatus.CLOSED


def test_cycle_records_ingestion_run(new_session):
    poll(new_session, SimulatorProvider(ANCHOR), start=0, end=0)
    with new_session() as session:
        run = session.scalars(select(m.IngestionRun)).one()
        assert run.snapshots_stored == len(DEFAULT_SCENARIOS)
        assert run.status.value == "succeeded"


class _PaidTracks(SimulatorProvider):
    """Simulador que se comporta como o FR24: a trilha completa custa créditos."""

    track_on_demand = True

    def __init__(self, anchor, scenarios):
        super().__init__(anchor, scenarios)
        self.track_calls = 0

    def fetch_track(self, external_id, now):
        self.track_calls += 1
        return super().fetch_track(external_id, now)


def test_paid_tracks_are_only_fetched_when_needed(new_session):
    normal = _PaidTracks(ANCHOR, (NORMAL,))
    poll(new_session, normal, start=-30, end=120)
    assert normal.track_calls == 0

    diverting = _PaidTracks(ANCHOR, (CANDIDATE_CHANGE,))
    poll(new_session, diverting, start=-30, end=160)
    with new_session() as session:
        event = events_by_flight(session)[CANDIDATE_CHANGE.flight_number]
        assert event.closure_reason == ClosureReason.POST_LANDING_WINDOW_ELAPSED
    assert 0 < diverting.track_calls < 14
