"""Dashboard API on the database a real cycle wrote (recorded responses, SQLite)."""

from fastapi.testclient import TestClient

from app.web.main import app
from tests.test_cycle import env, fr24_route, settings, vector  # noqa: F401  (fixture)
from tests.test_detection import BCN, LLEIDA, ZAZ, fly
from tests.test_opensky import TOKEN_PATH


def _run_diversion(api, monkeypatch):
    from datetime import UTC, datetime

    from app import cycle
    from app.sources.factory import build_sources

    # Shift the tracks to "now" so /api/live sees them as recent.
    shift = (
        datetime.now(UTC).replace(second=0, microsecond=0)
        - fly(LLEIDA, ZAZ, 10, t0=12)[-1].observed_at
    )
    track = [p.__class__(**{**p.__dict__, "observed_at": p.observed_at + shift})
             for p in fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)]  # fmt: skip
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/api/usage", {"data": []})
    api.add("GET", "/api/flight-summary/light", fr24_route())
    st = settings()
    sources = build_sources(st, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st, sources, state, p.observed_at)
    monkeypatch.setenv("OPENSKY_CLIENT_ID", "id")
    monkeypatch.setenv("OPENSKY_CLIENT_SECRET", "s")
    from app.config import get_settings

    get_settings.cache_clear()


def test_dashboard_endpoints(env, api, monkeypatch):  # noqa: F811
    _run_diversion(api, monkeypatch)
    client = TestClient(app)
    assert client.get("/health").json() == {"ok": True}
    s = client.get("/api/summary").json()
    assert s["last_cycle"]["source"] == "opensky" and s["last_cycle"]["aircraft"] == 1
    assert s["open_events"] == 1 and s["flights_today"] == 1
    spend = {x["source"]: x for x in s["spend"]}
    assert spend["opensky"]["used"] > 0 and spend["opensky"]["configured"]
    live = client.get("/api/live").json()
    assert live[0]["callsign"] == "VLG2001" and live[0]["origin"] == "MAD"
    assert live[0]["event"] == "possible" and live[0]["event_id"]
    assert live[0]["origin_ap"]["lat"] is not None
    assert live[0]["route_source"] == "fr24" and live[0]["route_verified"]
    assert s["route_checks_24h"]["routes_checked"] == 1
    track = client.get(f"/api/flights/{live[0]['flight_id']}/track").json()
    assert len(track) > 5 and {"lat", "lon", "at"} <= set(track[0])
    assert client.get("/api/flights/999/track").status_code == 404
    events = client.get("/api/events").json()
    e = events[0]
    assert (e["origin"], e["planned"], e["airport"], e["basis"]) == (
        "MAD",
        "BCN",
        "ZAZ",
        "inferred",
    )
    detail = client.get(f"/api/events/{e['id']}").json()
    assert detail["airports"]["candidate"]["iata"] == "ZAZ" and len(detail["track"]) > 5
    assert detail["history"] and detail["evidence"]
    assert client.get("/api/events?status=recent").status_code == 200
    assert client.get("/api/events?status=bad").status_code == 400
    assert client.get("/api/events/999").status_code == 404
    assert e["candidate_ap"]["iata"] == "ZAZ"
    page = client.get("/")
    assert page.status_code == 200 and "Flight Disruption Monitor" in page.text
    for asset in ("/static/app.js", "/static/style.css", "/static/vendor/d3.min.js"):
        assert client.get(asset).status_code == 200
    world = client.get("/static/world.json").json()
    assert world["type"] == "FeatureCollection" and len(world["features"]) > 100


def test_empty_database(env):  # noqa: F811
    client = TestClient(app)
    s = client.get("/api/summary").json()
    assert s["last_cycle"] is None and s["open_events"] == 0
    assert client.get("/api/live").json() == [] and client.get("/api/events").json() == []
