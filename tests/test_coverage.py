"""Wingbits by region next to OpenSky, and the comparison of the two (B12)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app import cycle
from app.config import Settings
from app.flows import coverage
from app.sources.factory import build_sources
from app.sources.models import AircraftState
from app.storage import db, repo
from app.storage.tables import CycleRow
from tests.test_cycle import env, vector  # noqa: F401  (fixture)
from tests.test_detection import BCN, fly
from tests.test_opensky import TOKEN_PATH

NOW = datetime(2026, 11, 29, 17, 40, tzinfo=UTC)


def st(hexid, callsign, lat, lon, source="opensky", alt=30000, secs=0):
    return AircraftState(source, hexid, callsign, lat, lon, NOW + timedelta(seconds=secs), False,
                         altitude_ft=alt)  # fmt: skip


def test_default_regions_fit_the_monthly_plan():
    per_day = coverage.requests_per_day(coverage.REGIONS)
    assert per_day == 864  # 1 request every 2 min + 2 every 20 min
    assert per_day * 31 < 30000
    assert sum(len(r.boxes) for r in coverage.REGIONS[:3]) <= coverage.MAX_BOXES_PER_REQUEST
    assert all(b["w"] <= 150 and b["h"] <= 150 for r in coverage.REGIONS for b in r.boxes)


def test_region_intervals_can_be_changed_or_turned_off():
    regions = coverage.regions_from("Nordeste:10, norte:0")
    by = {r.name: r.every_minutes for r in regions}
    assert by == {"Sul": 2, "Sudeste": 2, "Centro-Oeste": 2, "Nordeste": 10, "Norte": 0}
    assert [r.name for r in coverage.due(regions, {}, NOW)] == [
        "Sul", "Sudeste", "Centro-Oeste", "Nordeste"]  # fmt: skip
    last = {r.name: NOW for r in regions}
    assert coverage.due(regions, last, NOW + timedelta(minutes=2))[0].name == "Sul"
    assert "Nordeste" not in [
        r.name for r in coverage.due(regions, last, NOW + timedelta(minutes=2))
    ]


def test_pace_stretches_the_intervals_when_the_month_runs_ahead():
    mid = datetime(2026, 11, 16, tzinfo=UTC)  # half of November
    assert coverage.pace(15000, 30000, mid) == 1.0
    assert coverage.pace(22500, 30000, mid) == 1.5


def test_compare_counts_who_saw_what_and_how_far_apart():
    porto_alegre, curitiba, recife = (-30.0, -51.2), (-25.5, -49.2), (-8.1, -34.9)
    opensky = [st("a1", "AZU2732", *curitiba), st("a2", "GLO1000", *recife)]
    wingbits = [
        st("a1", "AZU2732", curitiba[0] + 0.001, curitiba[1], "wingbits", secs=1),
        st("a3", "AZU2915", *porto_alegre, source="wingbits"),
    ]
    out = coverage.compare(opensky, wingbits, coverage.REGIONS, ["AZU"])
    assert out["Sul"]["only_wingbits"] == 1 and out["Sul"]["monitored_only_wingbits"] == 1
    assert out["Sudeste"]["both"] == 0 and out["Sul"]["both"] == 1  # Curitiba is in "Sul"
    assert out["Sul"]["median_distance_nm"] < 0.1 and out["Sul"]["median_gap_s"] == 1
    assert out["Nordeste"]["only_opensky"] == 1 and out["Nordeste"]["monitored_only_opensky"] == 0


def test_the_cycle_adds_wingbits_aircraft_and_stores_the_comparison(env, api):  # noqa: F811
    p = fly((41.45, -0.2), BCN, 1)[0]
    api.add("POST", TOKEN_PATH, {"access_token": "t", "expires_in": 1800})
    api.add("GET", "/api/states/all", {"states": [vector(p)]})
    api.add("GET", "/v1/account/usage", {"monthlyUsed": 16, "monthlyLimit": 30000,
                                         "features": {"geoQueryMaxNm": 150}})  # fmt: skip
    api.add("POST", "/v1/flights", [{"alias": "Sul:r0c0", "data": [
        {"h": "e4a1b2", "f": "AZU2915", "la": -29.14, "lo": -50.94, "ab": 28025,
         "ra": p.observed_at.isoformat(), "og": False}]}])  # fmt: skip
    settings = Settings(_env_file=None, run_mode="live", opensky_client_id="id",
                        opensky_client_secret="s", wingbits_api_key="w",
                        monitored_airlines="VLG,AZU")  # fmt: skip
    sources = build_sources(settings, transport=api.transport)
    state = cycle.CycleState()
    cycle.run_once(settings, sources, state, p.observed_at)

    with db.session_scope() as s:
        azul = repo.flight_for(s, "AZU2915", p.observed_at)
        assert azul is not None and repo.flight_for(s, "VLG2001", p.observed_at) is not None
        row = s.scalar(select(CycleRow))
        cov = row.coverage
        assert cov["regions"] == ["Sul", "Sudeste", "Centro-Oeste", "Nordeste", "Norte"]
        assert cov["requests"] == 3  # 179 boxes, 80 per request
        assert cov["by_region"]["Sul"]["monitored_only_wingbits"] == 1
    posts = [r for r in api.requests if r.url.path == "/v1/flights"]
    assert len(posts) == 3 and all(len(api.body(api.requests.index(r))) <= 80 for r in posts)

    # Two minutes later only the 2-minute regions are asked: one request.
    api.add("GET", "/api/states/all", {"states": [vector(p)]})
    cycle.run_once(settings, sources, state, p.observed_at + timedelta(minutes=2))
    assert len([r for r in api.requests if r.url.path == "/v1/flights"]) == 4

    from fastapi.testclient import TestClient

    from app.web.main import app

    data = TestClient(app).get("/api/coverage?hours=24").json()
    sul = next(r for r in data["regions"] if r["region"] == "Sul")
    assert sul["queries"] == 2 and sul["monitored_only_wingbits"] == 1
    assert data["wingbits_requests"] == 4
