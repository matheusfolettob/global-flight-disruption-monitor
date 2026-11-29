"""Coverage grid (B13): cells, where the airlines fly, and the free hole clues."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cycle
from app.coverage import footprint, grid, observe
from app.sources.factory import build_sources
from app.sources.models import AircraftState, Airport
from app.storage import db
from app.storage.tables import CellFlightRow, CellHourRow, CellRow
from app.web.main import app
from tests.test_cycle import env, settings, vector  # noqa: F401  (fixture)
from tests.test_detection import BCN, fly
from tests.test_opensky import TOKEN_PATH

T = datetime(2026, 11, 29, 17, 0, tzinfo=UTC)
AP = {
    "LEMD": Airport("LEMD", "MAD", "Madrid", 40.472, -3.561),
    "LEBL": Airport("LEBL", "BCN", "Barcelona", 41.297, 2.078),
    "SBPA": Airport("SBPA", "POA", "Porto Alegre", -29.994, -51.171),
    "SBCT": Airport("SBCT", "CWB", "Curitiba", -25.528, -49.176),
    "YSSY": Airport("YSSY", "SYD", "Sydney", -33.946, 151.177),
    "YMML": Airport("YMML", "MEL", "Melbourne", -37.669, 144.841),
}


def test_cells_are_wingbits_boxes_and_cover_every_point():
    for lat in (-89, -60, -33.9, -0.1, 0.0, 41.3, 59.9, 72, 89.9):
        for lon in (-180, -51.2, 0, 2.08, 151.2, 179.99):
            cell = grid.cell_of(lat, lon)
            lamin, lomin, lamax, lomax = grid.bounds(cell)
            assert lamin <= lat <= lamax and lomin <= lon <= lomax + 1e-9
            box = grid.query_box(cell)
            assert box["w"] <= 150 and box["h"] <= 150
    route = grid.cells_along(*[AP["LEMD"].latitude, AP["LEMD"].longitude],
                             *[AP["LEBL"].latitude, AP["LEBL"].longitude])  # fmt: skip
    assert grid.cell_of(40.472, -3.561) in route and grid.cell_of(41.297, 2.078) in route
    assert 3 <= len(route) <= 6  # ~260 nm


def test_scope_follows_the_airlines_routes_and_adding_qantas_adds_australia():
    rows = [(f"VLG{i}", "VLG", "LEMD-LEBL") for i in range(12)]
    rows += [(f"AZU{i}", "AZU", "SBPA-SBCT") for i in range(4)]
    plan = footprint.planned(rows, AP)
    cells = {c.cell: c for c in footprint.scope(plan, {}, min_routes=10)}
    assert grid.cell_of(40.472, -3.561) in cells  # 12 Vueling routes
    assert grid.cell_of(-29.994, -51.171) not in cells  # 4 routes: below the minimum...
    seen = {grid.cell_of(-29.994, -51.171): 5.0}  # ...unless flights are seen there
    cells = {c.cell: c for c in footprint.scope(plan, seen, min_routes=10)}
    assert cells[grid.cell_of(-29.994, -51.171)].reason == "observed"
    assert not any(-45 < grid.center(c)[0] < -10 and grid.center(c)[1] > 110 for c in cells)

    rows += [(f"QFA{i}", "QFA", "YSSY-YMML") for i in range(15)]
    cells = {c.cell: c for c in footprint.scope(footprint.planned(rows, AP), {}, min_routes=10)}
    sydney = cells[grid.cell_of(-33.946, 151.177)]
    assert sydney.airlines == ("QFA",) and "YSSY" in sydney.airports


def at(callsign, lat, lon, minute, alt=30000, ground=False):
    return AircraftState("opensky", "abc", callsign, lat, lon, T + timedelta(minutes=minute),
                         ground, altitude_ft=alt)  # fmt: skip


def test_tracker_marks_lost_after_four_minutes_and_found_when_back_airborne():
    tr = observe.Tracker()
    assert tr.update(T, {"AZU2732": at("AZU2732", -28.54, -50.48, 0, alt=22000)}) == []
    assert tr.update(T + timedelta(minutes=2), {}) == []  # one missing snapshot: not yet
    lost = tr.update(T + timedelta(minutes=4), {})
    assert [(c.kind, c.cell, c.low) for c in lost] == [
        ("lost", grid.cell_of(-28.54, -50.48), False)
    ]
    assert tr.update(T + timedelta(minutes=6), {}) == []  # counted once
    back = tr.update(T + timedelta(minutes=10), {"AZU2732": at("AZU2732", -27.0, -49.0, 10)})
    assert back[0].kind == "found" and back[0].gap_minutes == 10
    # landing normally (on the ground) then disappearing is not a hole
    tr.update(T, {"VLG1": at("VLG1", 41.29, 2.07, 0, alt=0, ground=True)})
    assert tr.update(T + timedelta(minutes=8), {}) == []


def test_the_cycle_fills_the_grid_without_calling_any_api(env, api):  # noqa: F811
    track = fly((41.45, -0.2), BCN, 6)
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    for p in track:
        api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/api/usage", {"data": []})
    st_settings = settings()
    st_settings.scope_min_routes = 1
    sources = build_sources(st_settings, transport=api.transport)
    state = cycle.CycleState()
    for p in track:
        cycle.run_once(st_settings, sources, state, p.observed_at)
    paths = {r.url.path for r in api.requests}
    assert paths <= {TOKEN_PATH, "/api/states/all", "/api/usage"}
    with db.session_scope() as s:
        scope = s.scalars(select(CellRow)).all()
        assert scope and all(c.reason in ("planned", "both", "observed") for c in scope)
        flights = s.scalars(select(CellFlightRow)).all()
        assert {f.callsign for f in flights} == {"VLG2001"} and all(f.opensky for f in flights)
        assert s.scalars(select(CellHourRow)).all()
    data = TestClient(app).get("/api/scope").json()
    assert data["cells"] == len(scope)
    cell = next(c for c in data["scope"] if c["monitored_flights"]["only_opensky"])
    assert cell["opensky_per_snapshot"] > 0 and "BCN" in sum(
        (c["airports"] for c in data["scope"]), []
    )
