"""The cycle end to end on SQLite with recorded responses: a Vueling flight diverts."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app import cycle
from app.config import Settings, get_settings
from app.sources.factory import build_sources
from app.storage import db, repo
from app.storage import routes as routes_loader
from app.storage.tables import AirportRow, Base, CycleRow, EventRow
from tests.test_detection import AIRPORTS, BCN, LLEIDA, T0, ZAZ, fly
from tests.test_opensky import TOKEN_PATH


def vector(state):
    return ["3443d1", "VLG2001 ", "Spain", state.observed_at.timestamp(),
            state.observed_at.timestamp(), state.longitude, state.latitude, 9144.0,
            state.on_ground, 216.0, 270.0, -5.0, None, 9300.0, "1000", False, 0]  # fmt: skip


def fr24_route(orig="LEMD", dest="LEBL", actual=None, callsign="VLG2001"):
    """FR24 flight summary light for a live flight (what the route check reads)."""
    return {"data": [{"fr24_id": "z", "flight": "VY2001", "callsign": callsign,
                      "orig_icao": orig, "dest_icao": dest, "dest_icao_actual": actual,
                      "flight_ended": False, "first_seen": "2026-11-29T09:00:00Z",
                      "last_seen": "2026-11-29T10:20:00Z"}]}  # fmt: skip


@pytest.fixture
def env(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'cycle.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    Base.metadata.create_all(db.get_engine())
    with db.session_scope() as s:
        for a in AIRPORTS.values():
            s.add(AirportRow(icao=a.icao, iata=a.iata, name=a.name, kind="large_airport",
                             country="ES", latitude=a.latitude, longitude=a.longitude))  # fmt: skip
        routes_loader.load(s, "VLG2001,VLG,2001,VLG,LEMD-LEBL\n", ["VLG"], T0)
    yield
    get_settings.cache_clear()
    db.get_engine.cache_clear()


def settings():
    return Settings(_env_file=None, run_mode="live", opensky_client_id="id",
                    opensky_client_secret="s", fr24_api_token="f")  # fmt: skip


def test_a_diversion_goes_from_possible_to_confirmed(env, api):
    # MAD -> BCN, past Zaragoza, turns back west to Zaragoza; positions every 2 minutes.
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/api/usage", {"data": []})
    api.add("GET", "/api/flight-summary/light", {"data": [{
        "fr24_id": "z", "flight": "VY2001", "callsign": "VLG2001", "orig_icao": "LEMD",
        "dest_icao": "LEBL", "dest_icao_actual": "LEZG", "flight_ended": False,
        "first_seen": "2026-11-29T09:00:00Z", "last_seen": "2026-11-29T10:20:00Z"}]})  # fmt: skip

    st_settings = settings()
    sources = build_sources(st_settings, transport=api.transport)
    state = cycle.CycleState()
    states_seen = []
    for p in track:
        stats, errors = cycle.run_once(st_settings, sources, state, p.observed_at)
        assert not {k for k in errors if not k.startswith("usage")}
        with db.session_scope() as s:
            ev = s.scalar(select(EventRow))
            states_seen.append(ev.state if ev else None)

    assert states_seen[0] is None
    assert "possible" in states_seen or "confirmed" in states_seen
    with db.session_scope() as s:
        ev = s.scalar(select(EventRow))
        assert ev.state == "confirmed" and ev.airport_icao == "LEZG" and ev.basis == "provider"
        assert [h["state"] for h in ev.history][-1] == "confirmed"
        assert len(s.scalars(select(CycleRow)).all()) == len(track)
        assert repo.counts(s)["positions"] == len(track)
        assert s.scalar(select(CycleRow)).position_source == "opensky"


def test_a_normal_flight_opens_nothing_and_routes_are_free(env, api):
    track = fly((41.45, -0.2), BCN, 8)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/api/usage", {"data": []})
    st_settings = settings()
    sources = build_sources(st_settings, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st_settings, sources, state, p.observed_at)
    with db.session_scope() as s:
        assert s.scalar(select(EventRow)) is None
        flight = repo.flight_for(s, "VLG2001", T0)
        assert flight.destination_icao == "LEBL" and flight.route_source == "routebook"
    assert not any(r.url.path == "/api/flight-summary/light" for r in api.requests)
    assert sources.budget.buckets["opensky"].used == 4 * len(track)


def test_open_event_closes_after_three_hours_without_data(env, api):
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/api/states/all", {"states": []})
    api.add("GET", "/api/usage", {"data": []})
    api.add("GET", "/api/flight-summary/light", fr24_route())  # route checked: same
    st_settings = settings()
    sources = build_sources(st_settings, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st_settings, sources, state, p.observed_at)
    later = track[-1].observed_at + timedelta(hours=3, minutes=5)
    cycle.run_once(st_settings, sources, state, later)
    with db.session_scope() as s:
        ev = s.scalar(select(EventRow))
        assert ev.state == "closed" and ev.closure == "no_landing_reported"


def test_refuses_to_run_outside_live_mode(monkeypatch):
    monkeypatch.setenv("RUN_MODE", "simulator")
    get_settings.cache_clear()
    with pytest.raises(SystemExit):
        cycle.main(["--once"])
    get_settings.cache_clear()
