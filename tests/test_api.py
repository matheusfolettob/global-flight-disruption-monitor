"""API do painel lendo o que o ciclo de alertas gravou (precisa de TEST_DATABASE_URL)."""

import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.alerts.cycle import CycleSettings, run_cycle
from app.api.main import app
from app.providers.simulator.provider import SimulatorProvider
from app.providers.simulator.scenarios import DEFAULT_SCENARIOS, DIVERSION, LATE_CONFIRMATION
from app.repositories.db import get_session

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL não definido (testes de banco)"
)

ANCHOR = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def client():
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_engine(TEST_DATABASE_URL)
    provider = SimulatorProvider(ANCHOR)
    # Ciclos a cada 15 min até t=45: DIVERSION confirmada e ainda ativa.
    for t in range(-30, 46, 15):
        with Session(engine, expire_on_commit=False) as session:
            run_cycle(session, provider, ANCHOR + timedelta(minutes=t), CycleSettings())

    def override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE providers, airports CASCADE"))
    engine.dispose()


def test_summary_counts_tracked_flights_and_active_alerts(client):
    body = client.get("/summary").json()
    assert body["flights_tracked"] == len(DEFAULT_SCENARIOS)
    assert body["active_alerts"] >= 1
    assert body["last_cycle_status"] == "succeeded"


def test_active_alerts_show_confirmed_and_estimated_airports(client):
    items = {a["flight_number"]: a for a in client.get("/alerts?status=active").json()}
    diversion = items[DIVERSION.flight_number]
    assert diversion["state"] == "confirmed"
    assert diversion["candidate_airport"]["icao"] == "LEGE"
    assert diversion["candidate_confirmed"] is True
    assert diversion["last_data_at"] is not None
    assert diversion["position"] is not None
    # Em t=45 o desvio para Reus ainda não foi detectado.
    assert LATE_CONFIRMATION.flight_number not in items


def test_alert_detail_has_track_timeline_and_evidence(client):
    first = client.get("/alerts?status=active").json()[0]
    detail = client.get(f"/alerts/{first['id']}").json()
    assert len(detail["track"]) > 10
    assert detail["timeline"][0]["from_state"] is None
    assert detail["evidence"]


def test_history_filters(client):
    assert client.get("/alerts?status=closed").json() == []
    assert client.get("/alerts?airline=XXX").json() == []
    assert client.get("/alerts?airline=vlg").json()


def test_unknown_alert_is_404(client):
    assert client.get("/alerts/00000000-0000-0000-0000-000000000000").status_code == 404


def test_live_flights_show_airborne_flights_with_alert_state(client):
    flights = client.get("/flights/live").json()
    assert flights, "deveria haver voos no ar em t=45"
    assert all(f["position"]["on_ground"] is not True for f in flights)
    numbers = [f["flight_number"] for f in flights]
    assert len(numbers) == len(set(numbers)), "um ponto por voo"
    by_number = {f["flight_number"]: f for f in flights}
    diversion = by_number.get(DIVERSION.flight_number)
    if diversion is not None:
        assert diversion["alert_state"] == "confirmed"
        assert diversion["alert_id"] is not None
    assert any(f["alert_id"] is None for f in flights)


def test_flight_track_returns_positions_oldest_first(client):
    flight = client.get("/flights/live").json()[0]
    track = client.get(f"/flights/{flight['flight_id']}/track").json()
    assert len(track) > 1
    times = [p["observed_at"] for p in track]
    assert times == sorted(times)


def test_dashboard_is_served_at_root(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Global Flight Disruption Monitor" in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/health").json()["status"] == "ok"
