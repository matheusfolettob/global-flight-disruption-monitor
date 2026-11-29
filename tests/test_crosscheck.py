"""Daily crosscheck against FR24 (B15): FR24's facts next to what the system did."""

from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import crosscheck
from app.config import Settings
from app.sources.factory import build_sources
from app.sources.fr24 import FR24Client
from app.sources.models import FlightSummary
from app.storage import db
from app.storage.tables import CrosscheckFlightRow, EventRow, FlightRow, PositionRow
from app.web.main import app
from tests.test_cycle import env  # noqa: F401  (fixture)

DAY = date(2026, 11, 29)
T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)


def row(fid, callsign, orig, dest, actual, takeoff_min, landed_min, ended=True):
    at = lambda m: (T0 + timedelta(minutes=m)).isoformat()  # noqa: E731
    return {"fr24_id": fid, "callsign": callsign, "flight": "VY" + callsign[3:],
            "operating_as": "VLG", "orig_icao": orig, "dest_icao": dest,
            "dest_icao_actual": actual, "first_seen": at(takeoff_min - 10),
            "datetime_takeoff": at(takeoff_min),
            "datetime_landed": at(landed_min) if landed_min else None,
            "flight_ended": ended}  # fmt: skip


def summary(**kw):
    base = dict(fr24_id="x", callsign="VLG1", flight="VY1", operating_as="VLG", registration=None,
                aircraft_type=None, icao24=None, origin_icao="LEMD",
                planned_destination_icao="LEBL", actual_destination_icao=None,
                takeoff_at=T0, landed_at=T0 + timedelta(hours=1), first_seen=None,
                last_seen=None, ended=True)  # fmt: skip
    return FlightSummary(**{**base, **kw})


def test_category_from_fr24():
    assert crosscheck.category(summary(actual_destination_icao="LEBL")) == "normal"
    assert crosscheck.category(summary()) == "normal"
    assert crosscheck.category(summary(actual_destination_icao="LEZG")) == "diverted"
    assert crosscheck.category(summary(actual_destination_icao="LEMD")) == "returned"
    assert crosscheck.category(summary(landed_at=None)) is None  # still flying


def test_operator_query_splits_a_full_window(api, budget, now):
    full = [row(f"f{i}", f"VLG{i}", "LEMD", "LEBL", "LEBL", 0, 60) for i in range(20)]
    half1 = [row(f"a{i}", f"VLG1{i}", "LEMD", "LEBL", "LEBL", 0, 60) for i in range(3)]
    half2 = [row(f"b{i}", f"VLG2{i}", "LEMD", "LEBL", "LEBL", 40, 90) for i in range(3)]
    api.add("GET", "/api/flight-summary/light", {"data": full})
    api.add("GET", "/api/flight-summary/light", {"data": half1})
    api.add("GET", "/api/flight-summary/light", {"data": half2})
    api.add(
        "GET",
        "/api/flight-summary/light",
        {"data": [row("z", "VLG9", "LEMD", "LEBL", "LEBL", 70, 130)]},
    )
    client = FR24Client("t", budget, transport=api.transport, clock=lambda: now)
    budget.buckets["fr24"].nominal = 10000
    out = client.summaries_by_operator("vlg", T0, T0 + timedelta(hours=2), timedelta(hours=1))
    assert len(out) == 27  # 20 + 3 + 3 + 1, no duplicates
    windows = [(p["flight_datetime_from"], p["flight_datetime_to"]) for p in
               (api.params(i) for i in range(len(api.requests)))]  # fmt: skip
    assert windows[0] == ("2026-11-29T10:00:00", "2026-11-29T11:00:00")
    assert windows[1] == ("2026-11-29T10:00:00", "2026-11-29T10:30:00")
    assert windows[2] == ("2026-11-29T10:30:00", "2026-11-29T11:00:00")
    assert all(api.params(i)["operating_as"] == "VLG" for i in range(len(api.requests)))


def _ours():
    with db.session_scope() as s:
        flights = {}
        for cs in ("VLG1", "VLG2", "VLG3", "VLG4"):
            f = FlightRow(callsign=cs, icao24="abc", airline_icao="VLG", service_date=DAY,
                          first_seen=T0, last_seen=T0 + timedelta(hours=1))  # fmt: skip
            s.add(f)
            s.flush()
            flights[cs] = f.id
        # VLG1: seen every 2 minutes for the whole hour, alert 20 min before landing at LEZG
        for m in range(0, 61, 2):
            s.add(PositionRow(flight_id=flights["VLG1"], source="opensky", latitude=41,
                              longitude=-1, on_ground=False, altitude_ft=30000,
                              observed_at=T0 + timedelta(minutes=m)))  # fmt: skip
        ev = dict(icao24="abc", origin_icao="LEMD", planned_destination_icao="LEBL",
                  kind="diversion", basis="inferred", confidence=0.8)  # fmt: skip
        s.add(EventRow(flight_id=flights["VLG1"], callsign="VLG1", state="confirmed",
                       airport_icao="LEZG", opened_at=T0 + timedelta(minutes=40),
                       last_data_at=T0, **ev))  # fmt: skip
        # VLG3: normal flight, but we opened an alert -> false alarm
        s.add(EventRow(flight_id=flights["VLG3"], callsign="VLG3", state="possible",
                       airport_icao="LEVC", opened_at=T0 + timedelta(minutes=30),
                       last_data_at=T0, **ev))  # fmt: skip
        # VLG4: an alert that the route check closed (B11) does not count
        s.add(EventRow(flight_id=flights["VLG4"], callsign="VLG4", state="closed",
                       closure="route_corrected", airport_icao="LEVC",
                       opened_at=T0 + timedelta(minutes=30), last_data_at=T0, **ev))  # fmt: skip


def test_run_day_puts_fr24_next_to_our_alerts(env, api):  # noqa: F811
    _ours()
    api.add("GET", "/api/usage", {"data": [{"endpoint": "x", "credits": 100}]})
    api.add("GET", "/api/usage", {"data": [{"endpoint": "x", "credits": 110}]})
    api.add("GET", "/api/flight-summary/light", {"data": [
        row("1", "VLG1", "LEMD", "LEBL", "LEZG", 0, 60),   # diverted, detected 20 min before
        row("2", "VLG2", "LEMD", "LEBL", "LEMD", 0, 50),   # returned, never seen: missed
        row("3", "VLG3", "LEMD", "LEBL", "LEBL", 0, 60),   # normal with an alert: false alarm
        row("4", "VLG4", "LEMD", "LEBL", "LEBL", 0, 60),   # normal, corrected route: ok
        row("5", "VLG5", "LEMD", "LEBL", None, 0, None, ended=False),  # still flying: skipped
    ]})  # fmt: skip
    settings = Settings(_env_file=None, run_mode="live", fr24_api_token="t")
    sources = build_sources(settings, transport=api.transport)
    sources.fr24._http.limiter.per_minute = None  # 96 windows a day: no real waiting in tests
    run = crosscheck.run_day(settings, sources, DAY, "VLG", T0 + timedelta(days=1))
    assert (run.flights, run.diverted, run.returned) == (4, 1, 1)
    assert (run.detected, run.late, run.missed, run.false_alarms) == (1, 0, 1, 1)
    assert run.credits == 10 and run.complete and run.seen_flights == 1
    with db.session_scope() as s:
        by = {r.callsign: r for r in s.scalars(select(CrosscheckFlightRow))}
        assert by["VLG1"].lead_minutes == 20 and by["VLG1"].airport_right is True
        assert by["VLG1"].coverage_pct == 100 and by["VLG1"].opensky_points == 31
        assert by["VLG2"].outcome == "missed" and by["VLG2"].coverage_pct == 0
        assert by["VLG4"].outcome == "ok"

    client = TestClient(app)
    assert client.get("/api/crosscheck").json()[0]["detected"] == 1
    day = client.get("/api/crosscheck/2026-11-29").json()
    assert [f["outcome"] for f in day["flights"]] == ["detected", "missed", "false_alarm"]
    assert day["ok_flights"] == 1 and day["coverage_buckets"]["0"] == 3
    assert client.get("/api/crosscheck/2026-11-01").status_code == 404


def test_due_day_waits_for_the_hour():
    assert crosscheck.due_day(datetime(2026, 11, 30, 2, 59, tzinfo=UTC), 3) is None
    assert crosscheck.due_day(datetime(2026, 11, 30, 3, 0, tzinfo=UTC), 3) == DAY


def test_due_day_skips_days_before_the_first():
    now = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)
    assert crosscheck.due_day(now, 3, first=DAY + timedelta(days=1)) is None
    assert crosscheck.due_day(now, 3, first=DAY) == DAY
