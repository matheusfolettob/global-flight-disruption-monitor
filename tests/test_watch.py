"""Watching a single flight of any airline, by callsign (entered on the dashboard)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cycle
from app.sources.convert import callsign_matches
from app.sources.factory import build_sources
from app.storage import db, repo
from app.storage.tables import EventRow
from app.web.main import app
from tests.test_cycle import env, fr24_route, settings, vector  # noqa: F401  (fixture)
from tests.test_detection import BCN, LLEIDA, T0, ZAZ, fly
from tests.test_opensky import TOKEN_PATH


def test_callsign_matches_an_airline_prefix_or_one_exact_callsign():
    assert callsign_matches("VLG24CL", ["VLG"])
    assert callsign_matches("RYR4AB", ["VLG", "RYR4AB"])
    assert not callsign_matches("RYR4AC", ["VLG", "RYR4AB"])
    assert not callsign_matches("RYR4AB", ["VLG"])


def test_watch_validates_renews_and_expires(env):  # noqa: F811
    with db.session_scope() as s:
        with pytest.raises(ValueError):
            repo.watch(s, "FR1234", T0)  # IATA flight number, not a callsign
        repo.watch(s, " ryr4ab ", T0)
        repo.watch(s, "RYR4AB", T0 + timedelta(hours=1))  # renews, no duplicate
        assert [w.callsign for w in repo.watched(s, T0 + timedelta(hours=12))] == ["RYR4AB"]
        assert repo.watched(s, T0 + timedelta(hours=13, minutes=1)) == []
        assert repo.unwatch(s, "RYR4AB") and not repo.unwatch(s, "RYR4AB")


def test_a_watched_flight_of_another_airline_is_followed_and_its_diversion_confirmed(env, api):  # noqa: F811
    # Ryanair is not monitored and not in the routes file: its route comes from FR24 (checked).
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        v = vector(p)
        v[1] = "RYR4AB  "
        api.add("GET", "/api/states/all", {"states": [v]})
    api.add("GET", "/api/usage", {"data": []})
    api.add("GET", "/api/flight-summary/light",
            fr24_route("LEMD", "LEBL", actual="LEZG", callsign="RYR4AB"))  # fmt: skip
    with db.session_scope() as s:
        repo.watch(s, "RYR4AB", track[0].observed_at)

    st = settings()
    sources = build_sources(st, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st, sources, state, p.observed_at)

    with db.session_scope() as s:
        flight = repo.flight_for(s, "RYR4AB", T0)
        assert flight.route_source == "fr24" and flight.destination_icao == "LEBL"
        ev = s.scalar(select(EventRow))
        assert ev.callsign == "RYR4AB" and ev.state == "confirmed" and ev.airport_icao == "LEZG"


def test_watch_endpoints(env):  # noqa: F811
    client = TestClient(app)
    assert client.post("/api/watch", json={"callsign": "FR 1234"}).status_code == 400
    r = client.post("/api/watch", json={"callsign": "tap1018"})
    assert r.status_code == 200 and r.json()["callsign"] == "TAP1018"
    assert [w["callsign"] for w in client.get("/api/watch").json()] == ["TAP1018"]
    assert client.delete("/api/watch/TAP1018").status_code == 200
    assert client.delete("/api/watch/TAP1018").status_code == 404
    assert client.get("/api/watch").json() == []
