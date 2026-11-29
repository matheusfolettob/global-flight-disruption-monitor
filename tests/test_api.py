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
            run_cycle(
                session,
                provider,
                ANCHOR + timedelta(minutes=t),
                CycleSettings(collection_method="simulator"),
            )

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


def test_tracked_flights_is_the_maps_all_airborne(client):
    """Same number in the header and on the map, from the same query."""
    live = client.get("/flights/live").json()
    assert live
    assert client.get("/summary").json()["flights_tracked"] == len(live)


def test_flight_the_last_full_cycle_no_longer_saw_leaves_the_map(client):
    from app.repositories.queries import live_flights

    sessions = app.dependency_overrides[get_session]()
    session = next(sessions)
    last_cycle = ANCHOR + timedelta(minutes=45)
    seen = live_flights(session, providers=["simulator"], since=last_cycle)
    assert len(seen) == len(client.get("/flights/live").json())
    # A flight whose latest position is older than the last cycle (minus 5 min) is gone.
    later = live_flights(session, providers=["simulator"], since=last_cycle + timedelta(hours=1))
    assert later == []
    sessions.close()


def test_flights_carry_card_details_and_the_position_source(client):
    flight = client.get("/flights/live?method=all").json()[0]
    assert flight["callsign"] == flight["airline_code"] + flight["flight_number"]
    assert flight["aircraft_type"] == "A320"
    assert flight["registration"] is None  # the simulator sends none
    assert flight["source"] == "simulator"
    assert flight["takeoff_at"] is not None
    assert "vertical_rate_fpm" in flight["position"]
    alert = client.get("/alerts?status=active").json()[0]
    assert alert["aircraft_type"] == "A320" and alert["source"] == "simulator"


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


def test_alerts_carry_and_filter_by_collection_method(client):
    items = client.get("/alerts").json()
    assert items and all(a["collection_method"] == "simulator" for a in items)
    assert client.get("/alerts?method=fr24").json() == []
    assert len(client.get("/alerts?method=simulator").json()) == len(items)
    assert all(f["collection_method"] == "simulator" for f in client.get("/flights/live").json())
    assert client.get("/summary").json()["collection_method"] == "simulator"


def test_collection_method_with_simulator(client, monkeypatch):
    import app.api.main as api
    from app.core.config import Settings

    monkeypatch.setattr(api, "get_settings", lambda: Settings(_env_file=None))
    body = client.get("/collection-method").json()
    assert body["active"] == "simulator"
    available = {o["id"]: o["available"] for o in body["options"]}
    assert available == {"fr24": False, "hybrid": False, "simulator": True}
    assert client.put("/collection-method", json={"method": "fr24"}).status_code == 409
    assert client.put("/collection-method", json={"method": "nope"}).status_code == 400


def test_collection_method_switch_with_fr24(client, monkeypatch):
    import app.api.main as api
    from app.core.config import Settings

    fr24 = Settings(provider="flightradar24", fr24_api_token="t", collection_method="fr24")
    monkeypatch.setattr(api, "get_settings", lambda: fr24)
    body = client.get("/collection-method").json()
    assert body["active"] == "fr24"
    hybrid = {o["id"]: o for o in body["options"]}["hybrid"]
    assert hybrid["available"] is False and "OPENSKY_CLIENT_ID" in hybrid["unavailable_reason"]
    assert client.put("/collection-method", json={"method": "hybrid"}).status_code == 409

    both = Settings(
        provider="flightradar24",
        fr24_api_token="t",
        opensky_client_id="id",
        opensky_client_secret="secret",
    )
    monkeypatch.setattr(api, "get_settings", lambda: both)
    response = client.put("/collection-method", json={"method": "hybrid"})
    assert response.status_code == 200 and response.json()["active"] == "hybrid"
    assert client.get("/collection-method").json()["active"] == "hybrid"
    # Without OpenSky configured the stored choice falls back to fr24.
    monkeypatch.setattr(api, "get_settings", lambda: fr24)
    assert client.get("/collection-method").json()["active"] == "fr24"


def test_dashboard_switches_from_simulator_to_fr24_when_the_token_exists(client, monkeypatch):
    import app.api.main as api
    from app.core.config import Settings

    sim_with_token = Settings(_env_file=None, provider="simulator", fr24_api_token="t")
    monkeypatch.setattr(api, "get_settings", lambda: sim_with_token)
    client.put("/collection-method", json={"method": "simulator"})
    assert client.get("/collection-method").json()["active"] == "simulator"
    response = client.put("/collection-method", json={"method": "fr24"})
    assert response.status_code == 200 and response.json()["active"] == "fr24"
    options = {o["id"]: o for o in response.json()["options"]}
    assert "every 15 min" in options["fr24"]["description"]
    assert "About 8 FR24 credits per flight" in options["fr24"]["credits_note"]
    assert "640/h with 20 flights" in options["fr24"]["credits_note"]
    client.put("/collection-method", json={"method": "simulator"})

    # The interval is configurable from the dashboard and the estimate follows it.
    response = client.put("/collection-method", json={"method": "fr24", "interval_minutes": 30})
    fr24 = {o["id"]: o for o in response.json()["options"]}["fr24"]
    assert fr24["interval_minutes"] == 30 and fr24["fr24_credits_per_day"] == 38400
    assert "every 30 min" in fr24["description"]
    bad = client.put("/collection-method", json={"method": "fr24", "interval_minutes": 0})
    assert bad.status_code == 400
    client.put("/collection-method", json={"method": "simulator", "interval_minutes": 15})


def test_map_and_active_alerts_never_mix_simulated_and_real_data(client, monkeypatch):
    import app.api.main as api
    from app.core.config import Settings

    monkeypatch.setattr(api, "get_settings", lambda: Settings(_env_file=None))
    assert client.get("/flights/live").json()  # active method: simulator
    assert client.get("/flights/live?method=fr24").json() == []
    assert client.get("/flights/live?method=all").json()

    real = Settings(_env_file=None, provider="flightradar24", fr24_api_token="t")
    monkeypatch.setattr(api, "get_settings", lambda: real)
    monkeypatch.setattr(api, "fr24_credits_24h", lambda *a: None)
    monkeypatch.setattr(api, "fr24_credits_month", lambda *a: None)
    client.put("/collection-method", json={"method": "fr24"})
    assert client.get("/flights/live").json() == []
    assert client.get("/alerts?status=active").json() == []
    assert client.get("/summary").json()["active_alerts"] == 0
    assert client.get("/alerts?status=active&method=all").json()
    client.put("/collection-method", json={"method": "simulator"})


def test_credit_meter_keeps_the_last_known_number_when_fr24_refuses(client, monkeypatch):
    from app.api import credits
    from app.core.config import Settings
    from app.providers.base import ProviderRateLimitedError
    from app.providers.fr24.client import FR24Client

    settings = Settings(_env_file=None, fr24_api_token="t")
    credits._cache.clear()
    credits._errors.clear()
    monkeypatch.setattr(FR24Client, "credits_used", lambda self, period: 4321)
    sessions = app.dependency_overrides[get_session]()
    session = next(sessions)
    assert credits.fr24_credits_24h(settings, session) == 4321

    def refuse(self, period):
        raise ProviderRateLimitedError("FR24 429")

    credits._cache.clear()  # as after a restart
    monkeypatch.setattr(FR24Client, "credits_used", refuse)
    assert credits.fr24_credits_24h(settings, session) == 4321
    assert "last known" in credits.fr24_credits_note(settings, session)
    credits._cache.clear()
    credits._errors.clear()
    session.commit()
    sessions.close()


def test_airlines_can_be_added_turned_off_and_removed(client, monkeypatch):
    import app.api.main as api
    from app.core.config import Settings

    monkeypatch.setattr(api, "get_settings", lambda: Settings(_env_file=None))
    assert [a["icao"] for a in client.get("/airlines").json()] == ["VLG"]
    assert client.get("/airlines").json()[0]["iata"] == "VY"
    assert any(c["iata"] == "IB" for c in client.get("/airlines/catalog").json())

    added = client.post("/airlines", json={"code": "IB"})
    assert added.status_code == 201 and added.json()["icao"] == "IBE"
    assert client.post("/airlines", json={"code": "IBE"}).status_code == 409
    assert client.post("/airlines", json={"code": "??"}).status_code == 400

    # Turning Vueling off hides its flights and alerts (the simulator flies Vueling).
    assert client.get("/flights/live").json()
    off = client.patch("/airlines/VLG", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    assert client.get("/flights/live").json() == []
    assert client.get("/alerts").json() == []
    assert client.get("/summary").json()["active_alerts"] == 0
    assert client.get("/alerts?method=all").json()

    assert client.delete("/airlines/IBE").status_code == 204
    assert client.delete("/airlines/IBE").status_code == 404
    client.patch("/airlines/VLG", json={"enabled": True})
    assert client.get("/flights/live").json()


def test_many_airlines_fit(client, monkeypatch):
    """Six or more airlines used to overflow the stored list (API answered 500)."""
    import app.api.main as api
    from app.core.config import Settings
    from app.repositories import runtime

    monkeypatch.setattr(api, "get_settings", lambda: Settings(_env_file=None))
    codes = ["IB", "UX", "FR", "U2", "TP", "AF", "KL", "LH", "LX", "AZ"]
    for code in codes:
        assert client.post("/airlines", json={"code": code}).status_code == 201, code
    assert len(client.get("/airlines").json()) == len(codes) + 1
    sessions = app.dependency_overrides[get_session]()
    session = next(sessions)
    now = datetime.now(UTC)
    runtime.save_airline_status(session, [a["icao"] for a in client.get("/airlines").json()],
                                {}, now)  # fmt: skip
    runtime.save_airlines(session, [{"icao": "VLG", "enabled": True}])
    runtime.set_value(session, runtime.AIRLINE_STATUS, "{}")
    session.commit()
    sessions.close()


def test_extra_airline_search_updates_tracked_flights_last_cycle_and_credits(client, monkeypatch):
    """Azul turned on: its extra search counts in the header right away (not 15 min later)."""
    import app.api.main as api
    from app.api import credits
    from app.core.config import Settings
    from app.providers.fr24.client import FR24Client
    from app.repositories import models as m
    from app.repositories import runtime
    from app.repositories.queries import summary

    real = Settings(_env_file=None, provider="flightradar24", fr24_api_token="t")
    monkeypatch.setattr(api, "get_settings", lambda: real)
    credits._cache.clear()
    credits._read_at.clear()
    monkeypatch.setattr(FR24Client, "credits_used", lambda self, period: 138)
    sessions = app.dependency_overrides[get_session]()
    session = next(sessions)
    runtime.save_airlines(session, [{"icao": "VLG", "enabled": True},
                                    {"icao": "AZU", "enabled": True}])  # fmt: skip
    client.put("/collection-method", json={"method": "fr24"})
    before = client.get("/summary").json()  # FR24 read now: 138

    now = datetime.now(UTC)
    runtime.save_airline_status(session, ["VLG"], {"VLG": 1}, now - timedelta(minutes=5))
    runtime.save_airline_status(session, ["AZU"], {"AZU": 20}, now)
    provider_id = session.scalar(text("SELECT id FROM providers LIMIT 1"))
    run = m.IngestionRun(provider_id=provider_id, started_at=now, finished_at=now,
                         status="succeeded", flights_requested=20,
                         collection_method="fr24-extra", credits_estimated=160)  # fmt: skip
    session.add(run)
    session.commit()

    body = client.get("/summary").json()
    assert datetime.fromisoformat(body["last_cycle_at"]) >= now - timedelta(seconds=1)
    assert body["fr24_credits_24h"] == 138 + 160  # FR24's number lags: our spend added
    assert body["fr24_credits_24h"] > before["fr24_credits_24h"]

    runtime.save_schedule(session, now + timedelta(minutes=10), None)
    session.commit()
    body = client.get("/summary").json()
    assert datetime.fromisoformat(body["next_cycle_at"]) == now + timedelta(minutes=10)
    assert body["next_follow_up_at"] is None

    assert summary(session).flights_tracked == 20  # the last run, before /summary replaces it

    session.delete(run)
    runtime.set_value(session, runtime.AIRLINE_STATUS, "{}")
    runtime.set_value(session, runtime.SCHEDULE, "")
    runtime.save_airlines(session, [{"icao": "VLG", "enabled": True}])
    session.commit()
    client.put("/collection-method", json={"method": "simulator"})
    credits._cache.clear()
    credits._read_at.clear()
    sessions.close()
