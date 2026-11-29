"""The 3 false alerts of 2026-11-29, replayed with their real OpenSky positions.

All three had a wrong route from the routes file (Vueling reuses callsigns) and the engine
read "moving away from the planned destination" as a diversion. With the route check (B11)
none of them may become an alert.
"""

from datetime import datetime

import pytest
from sqlalchemy import select

from app import cycle
from app.config import get_settings
from app.sources.factory import build_sources
from app.sources.models import AircraftState
from app.storage import db, repo
from app.storage import routes as routes_loader
from app.storage.tables import AirportRow, Base, CycleRow, EventRow
from tests.test_cycle import settings
from tests.test_opensky import TOKEN_PATH

AIRPORTS = {  # icao: (iata, lat, lon)
    "LIMC": ("MXP", 45.630, 8.723), "LEBL": ("BCN", 41.297, 2.078),
    "LEVC": ("VLC", 39.489, -0.482), "LIRQ": ("FLR", 43.810, 11.205),
    "LIMG": ("ALL", 44.050, 8.127), "LIMP": ("PMF", 44.825, 10.296),
    "LEBB": ("BIO", 43.301, -2.911), "LEPA": ("PMI", 39.552, 2.739),
    "LEPP": ("PNA", 42.770, -1.646), "EKBI": ("BLL", 55.740, 9.152),
    "LEMG": ("AGP", 36.675, -4.499), "LEMH": ("MAH", 39.863, 4.219),
}  # fmt: skip

# (callsign, file route, real route per FR24, [(time, lat, lon, heading, altitude)])
CASES = {
    "VLG48QJ": ("LIMC-LEBL", ("LEVC", "LIRQ"), [
        ("13:17:37", 41.8723, 4.3838, 50, 34025), ("13:19:34", 42.0282, 4.6320, 50, 34000),
        ("13:21:34", 42.1800, 4.8800, 50, 34000), ("13:23:34", 42.3300, 5.1300, 51, 34000),
        ("13:25:34", 42.4800, 5.3600, 51, 34000), ("13:27:09", 42.6254, 5.6028, 51, 34000),
        ("13:29:09", 42.7762, 5.8652, 52, 34000), ("13:31:10", 42.9278, 6.1325, 53, 34000),
        ("13:35:09", 43.1786, 6.7079, 72, 34000), ("13:37:13", 43.2587, 7.0408, 72, 34000),
        ("13:41:09", 43.4874, 7.6216, 59, 34000), ("13:43:11", 43.6148, 7.9141, 59, 34000),
        ("13:45:11", 43.7395, 8.2033, 59, 34000)]),
    "VLG6YX": ("LEBB-LEBL", ("LEPA", "LEBB"), [
        ("13:17:35", 39.7660, 2.1180, 312, 18200), ("13:19:34", 39.9056, 1.9151, 312, 22250),
        ("13:21:34", 40.0600, 1.7300, 315, 26000), ("13:23:34", 40.2200, 1.5300, 316, 29000),
        ("13:25:34", 40.3800, 1.3300, 317, 31500), ("13:27:09", 40.5457, 1.1298, 318, 32975),
        ("13:29:09", 40.7139, 0.9278, 318, 33000), ("13:31:10", 40.8830, 0.7236, 317, 33000),
        ("13:35:08", 41.2145, 0.3186, 317, 33000), ("13:37:13", 41.3855, 0.1074, 317, 33000),
        ("13:41:09", 41.7091, -0.2970, 316, 31075), ("13:43:12", 41.8728, -0.5167, 315, 31000),
        ("13:45:11", 42.0303, -0.7298, 315, 30975)]),
}  # fmt: skip
"""Real positions from the cycles of 2026-11-29 (a few gaps filled on the same line)."""


@pytest.fixture
def real_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'real.db'}")
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    Base.metadata.create_all(db.get_engine())
    with db.session_scope() as s:
        for icao, (iata, lat, lon) in AIRPORTS.items():
            s.add(AirportRow(icao=icao, iata=iata, name=iata, kind="large_airport",
                             country="XX", latitude=lat, longitude=lon))  # fmt: skip
        rows = "".join(f"{cs},VLG,{cs[3:]},VLG,{route}\n" for cs, (route, _, _) in CASES.items())
        routes_loader.load(s, rows, ["VLG"], datetime.fromisoformat("2026-11-29T12:00:00+00:00"))
    yield
    get_settings.cache_clear()
    db.get_engine.cache_clear()


def _states(callsign, points):
    out = []
    for t, lat, lon, hdg, alt in points:
        at = datetime.fromisoformat(f"2026-11-29T{t}+00:00")
        state = AircraftState("opensky", "34abcd", callsign, lat, lon, at, False,
                              altitude_ft=alt, ground_speed_kt=450, heading_deg=hdg)  # fmt: skip
        out.append(state)
    return out


def _vector(s):
    return ["34abcd", f"{s.callsign} ", "Spain", s.observed_at.timestamp(),
            s.observed_at.timestamp(), s.longitude, s.latitude, s.altitude_ft * 0.3048,
            False, 231.0, float(s.heading_deg), 0.0, None, None, "1000", False, 0]  # fmt: skip


def _replay(api, callsign, fr24_answer):
    _, _, points = CASES[callsign]
    track = _states(callsign, points)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [_vector(p)]})
    api.add("GET", "/api/usage", {"data": []})
    api.add("GET", "/api/flight-summary/light", fr24_answer)
    st = settings()
    sources = build_sources(st, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st, sources, state, p.observed_at)
    return sources


@pytest.mark.parametrize("callsign", list(CASES))
def test_wrong_file_route_is_corrected_by_fr24_and_no_alert_opens(real_env, api, callsign):
    _, (orig, dest), _ = CASES[callsign]
    answer = {"data": [{"fr24_id": "z", "flight": "VY" + callsign[3:], "callsign": callsign,
                        "orig_icao": orig, "dest_icao": dest, "flight_ended": False,
                        "first_seen": "2026-11-29T12:50:00Z"}]}  # fmt: skip
    sources = _replay(api, callsign, answer)
    with db.session_scope() as s:
        assert s.scalar(select(EventRow)) is None
        flight = repo.flight_for(s, callsign, datetime.fromisoformat("2026-11-29T13:00:00+00:00"))
        assert (flight.origin_icao, flight.destination_icao) == (orig, dest)
        assert flight.route_source == "fr24"
        checks = [c.route_checks for c in s.scalars(select(CycleRow)) if c.route_checks]
        assert sum(c["routes_corrected"] for c in checks) == 1
    asked = [r for r in api.requests if r.url.path == "/api/flight-summary/light"]
    assert len(asked) == 1  # one check, then the route is trusted
    assert sources.budget.buckets["fr24"].used == 1


@pytest.mark.parametrize("callsign", list(CASES))
def test_without_a_route_check_nothing_opens(real_env, api, callsign):
    _replay(api, callsign, {"data": []})  # FR24 does not know the flight
    with db.session_scope() as s:
        assert s.scalar(select(EventRow)) is None
        held = sum(c.route_checks["held"] for c in s.scalars(select(CycleRow)) if c.route_checks)
        assert held >= 1
    asked = [r for r in api.requests if r.url.path == "/api/flight-summary/light"]
    assert 1 <= len(asked) <= 3  # at most once every 10 minutes
