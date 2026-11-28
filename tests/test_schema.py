"""Testes do schema no PostgreSQL real, aplicado pela migração Alembic.

Precisam de TEST_DATABASE_URL apontando para um banco descartável (o CI sobe um).
"""

import os
import uuid
from datetime import UTC, date, datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.enums import AlertStatus, ClosureReason, EventState, EventType, ValueSource
from app.repositories import models as m

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL não definido (testes de banco)"
)

NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)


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
def session(engine):
    with engine.connect() as conn:
        trans = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        trans.rollback()


@pytest.fixture
def flight(session):
    gru = m.Airport(
        icao_code="SBGR", iata_code="GRU", name="Guarulhos", latitude=-23.43, longitude=-46.47
    )
    sdu = m.Airport(
        icao_code="SBRJ", iata_code="SDU", name="Santos Dumont", latitude=-22.91, longitude=-43.16
    )
    session.add_all([gru, sdu])
    session.flush()
    f = m.Flight(
        airline_code="LA",
        flight_number="3001",
        operational_date=date(2026, 11, 28),
        origin_airport_id=gru.id,
        planned_destination_airport_id=sdu.id,
    )
    session.add(f)
    session.flush()
    return f


def _event(flight, **kw):
    data = {
        "flight_id": flight.id,
        "type": EventType.DIVERSION,
        "state": EventState.POSSIBLE,
        "detected_at": NOW,
    }
    data.update(kw)
    return m.FlightEvent(**data)


def test_all_tables_created(engine):
    tables = set(inspect(engine).get_table_names())
    expected = {t.name for t in m.Base.metadata.sorted_tables}
    assert expected <= tables


def test_only_one_active_event_per_flight(session, flight):
    session.add(_event(flight, occurrence_seq=1))
    session.flush()
    session.add(_event(flight, occurrence_seq=2))
    with pytest.raises(IntegrityError, match="uq_flight_events_one_active_per_flight"):
        session.flush()


def test_new_occurrence_allowed_after_previous_closed(session, flight):
    session.add(
        _event(
            flight,
            occurrence_seq=1,
            state=EventState.CLOSED,
            closed_at=NOW,
            closure_reason=ClosureReason.DISMISSED,
        )
    )
    session.add(_event(flight, occurrence_seq=2))
    session.flush()


def test_candidate_airport_requires_source(session, flight):
    session.add(_event(flight, candidate_airport_id=flight.planned_destination_airport_id))
    with pytest.raises(IntegrityError, match="candidate_airport_has_source"):
        session.flush()


def test_landed_requires_landing_data(session, flight):
    session.add(_event(flight, state=EventState.LANDED))
    with pytest.raises(IntegrityError, match="landed_requires_landing"):
        session.flush()


def test_invalid_state_rejected_by_check(session, flight):
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO flight_events "
                "(id, flight_id, occurrence_seq, type, state, detected_at) "
                "VALUES (:id, :f, 1, 'diversion', 'maybe', now())"
            ),
            {"id": uuid.uuid4(), "f": flight.id},
        )


def test_one_alert_per_event(session, flight):
    event = _event(
        flight,
        candidate_airport_id=flight.planned_destination_airport_id,
        candidate_airport_source=ValueSource.INFERRED,
    )
    session.add(event)
    session.flush()
    for _ in range(2):
        session.add(
            m.Alert(
                event_id=event.id, status=AlertStatus.ACTIVE, opened_at=NOW, last_updated_at=NOW
            )
        )
    with pytest.raises(IntegrityError, match="uq_alerts_event_id"):
        session.flush()


def test_duplicate_snapshot_rejected(session, flight):
    provider = m.Provider(code="simulator", name="Simulador")
    session.add(provider)
    session.flush()
    for _ in range(2):
        session.add(
            m.FlightSnapshot(
                flight_id=flight.id, provider_id=provider.id, observed_at=NOW, received_at=NOW
            )
        )
    with pytest.raises(IntegrityError, match="uq_flight_snapshots"):
        session.flush()


def test_duplicate_flight_plan_rejected(session, flight):
    provider = m.Provider(code="simulator", name="Simulador")
    session.add(provider)
    session.flush()
    for _ in range(2):
        session.add(
            m.FlightPlan(
                flight_id=flight.id,
                provider_id=provider.id,
                observed_at=NOW,
                received_at=NOW,
                filed_alternates_icao=["SBGL"],
            )
        )
    with pytest.raises(IntegrityError, match="uq_flight_plans"):
        session.flush()


def test_closed_without_landing_reported_allowed(session, flight):
    session.add(
        _event(
            flight,
            state=EventState.CLOSED,
            closed_at=NOW,
            closure_reason=ClosureReason.NO_LANDING_REPORTED,
        )
    )
    session.flush()
