"""Dashboard API on a database the jobs wrote (recorded responses, SQLite)."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.pipeline import closure
from app.storage import db, repo
from app.web.main import app
from tests.test_pipeline import ZAZ, flying, fr24_row, run, wb_row, world  # noqa: F401


@pytest.fixture
def story(world, monkeypatch):  # noqa: F811
    """The diversion of test_pipeline, ending a few minutes ago (so it is 'live')."""
    w = world
    monkeypatch.setenv("FR24_API_TOKEN", "f")  # the dashboard shows which keys are set
    get_settings.cache_clear()
    t0 = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=30)
    w.listing = [fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL",
                          t0 - timedelta(minutes=50), takeoff=t0 - timedelta(minutes=35))]  # fmt: skip
    w.by_id["z1"] = {**w.listing[0], "dest_icao_actual": "LEZG"}
    w.path_at = t0 - timedelta(minutes=20)
    run(w, "listing", t0)
    lleida = (41.62, 0.60)
    w.aircraft = [wb_row("3443d1", "VLG2001", *lleida, t0)]
    run(w, "snapshot", t0)
    pos = flying(lleida, ZAZ, 3)
    w.aircraft = [wb_row("3443d1", "VLG2001", *pos, t0 + timedelta(minutes=15), heading=250)]
    run(w, "snapshot", t0 + timedelta(minutes=15))
    for minute in (17, 19, 21, 23):
        pos = flying(pos, ZAZ, 1)
        w.aircraft = [wb_row("3443d1", "VLG2001", *pos, t0 + timedelta(minutes=minute),
                             heading=250)]  # fmt: skip
        run(w, "watch", t0 + timedelta(minutes=minute))
    with db.session_scope() as s:
        w.ctx.airports = repo.airports(s)
        closure.close_day(w.ctx, s, t0.date(), "VLG", 400, t0 + timedelta(days=1), {})
    return t0


def test_dashboard_endpoints(story):
    client = TestClient(app)
    assert client.get("/health").json() == {"ok": True}

    s = client.get("/api/summary").json()
    assert s["runs"]["listing"]["stats"]["listed"] == 1
    assert s["runs"]["snapshot"]["ok"] and s["runs"]["watch"]["stats"]["watched"] == 1
    assert s["open_events"] == 1 and s["watched"] == 1 and s["airborne"] == 1
    spend = {x["source"]: x for x in s["spend"]}
    assert spend["wingbits"]["used"] > 0 and spend["fr24"]["configured"]

    live = client.get("/api/live").json()
    assert len(live) == 1 and live[0]["event"] == "confirmed" and live[0]["kind"] == "watch"
    assert live[0]["watch"]["reason"] == "receding" and live[0]["destination"] == "BCN"

    alerts = client.get("/api/events").json()
    assert alerts[0]["airport"] == "ZAZ" and alerts[0]["basis"] == "provider"
    detail = client.get(f"/api/events/{alerts[0]['id']}").json()
    assert {p["kind"] for p in detail["track"]} == {"snapshot", "watch", "path"}
    assert detail["registration"] == "EC-MLD" and detail["history"]
    assert client.get("/api/events/999").status_code == 404
    assert len(client.get(f"/api/flights/{alerts[0]['flight_id']}/track").json()) >= 6

    watches = client.get("/api/watches").json()
    assert watches[0]["flight"] == "VY2001" and watches[0]["ended_at"] is None

    cov = client.get("/api/coverage").json()
    assert [x["seen"] for x in cov["series"]] == [1, 1]

    days = client.get("/api/closure").json()
    assert days[0]["flights"] == 1 and days[0]["checked"] == 1
    day = client.get(f"/api/closure/{days[0]['day']}").json()
    assert day["flights"][0]["outcome"] in ("detected", "unknown", "late")
    assert client.get("/api/closure/2001-01-01").status_code == 404
    assert client.get("/api/closure/nope").status_code == 400


def test_page_and_assets_are_served(world):  # noqa: F811
    client = TestClient(app)
    assert "Flight Disruption Monitor" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200


def test_report_file(story):
    """The Markdown report reads the same story: one alert, confirmed by FR24 (ZAZ)."""
    client = TestClient(app)
    r = client.get("/api/report?days=3")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert "attachment" in r.headers["content-disposition"]
    md = r.text
    for section in ("## 1. Jobs", "## 2. Spend", "## 4. Wingbits coverage", "## 7. Closure",
                    "## 9. Every disruption", "## 11. Errors"):  # fmt: skip
        assert section in md
    assert "| VY2001 | MAD-BCN | diversion | confirmed | provider | 1.00 | ZAZ |" in md
    assert "| receding | 1 | 1 | 1 |" in md and "1 closed days" in md
