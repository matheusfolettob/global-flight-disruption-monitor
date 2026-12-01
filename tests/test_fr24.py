from datetime import UTC, datetime, timedelta

import pytest

from app.sources.fr24 import FR24Client, summary_cost
from app.sources.http import QuotaExceeded

LIVE = {"fr24_id": "3a1b2c", "flight": "VY1234", "callsign": "VLG24CL", "operating_as": "VLG",
        "type": "A320", "reg": "EC-MLD", "hex": "3443D1", "orig_icao": "LEBL",
        "dest_icao": "LEMD", "dest_icao_actual": None, "datetime_takeoff": "2026-11-29T10:05:00",
        "first_seen": "2026-11-29T09:50:00", "last_seen": "2026-11-29T11:59:00",
        "flight_ended": False}  # fmt: skip
DIVERTED = {
    **LIVE,
    "fr24_id": "3a1b2d",
    "dest_icao_actual": "LEZG",
    "datetime_landed": "2026-11-29T11:40:00",
    "flight_ended": True,
}


def client(api, budget, now):
    return FR24Client("tok", budget, transport=api.transport, clock=lambda: now)


def test_cost_live_ended_empty():
    assert summary_cost([LIVE, DIVERTED]) == 3
    assert summary_cost([]) == 1


def test_by_operator_sends_window_and_headers(api, budget, now):
    api.add("GET", "/api/flight-summary/light", {"data": [LIVE]})
    since = now.replace(hour=11, minute=30)
    rows = client(api, budget, now).summaries_by_operator(
        "vlg", since, since + timedelta(minutes=15)
    )
    p = api.params()
    assert p["operating_as"] == "VLG"
    assert p["flight_datetime_from"] == "2026-11-29T11:30:00"
    assert p["flight_datetime_to"] == "2026-11-29T11:45:00"
    h = api.requests[0].headers
    assert h["authorization"] == "Bearer tok" and h["accept-version"] == "v1"
    assert rows[0].icao24 == "3443d1" and rows[0].registration == "EC-MLD"
    assert budget.buckets["fr24"].used == 1


def test_by_operator_splits_a_full_window(api, budget, now):
    full = {"data": [{**LIVE, "fr24_id": f"f{i}"} for i in range(20)]}
    api.add("GET", "/api/flight-summary/light", full)
    api.add("GET", "/api/flight-summary/light", {"data": [{**LIVE, "fr24_id": "a"}]})
    api.add("GET", "/api/flight-summary/light", {"data": [{**LIVE, "fr24_id": "b"}]})
    since = now.replace(hour=6, minute=0)
    rows = client(api, budget, now).summaries_by_operator(
        "VLG", since, since + timedelta(minutes=15)
    )
    assert len(api.requests) == 3  # the full quarter-hour asked again in two halves
    assert api.params(1)["flight_datetime_to"] == "2026-11-29T06:07:30"
    assert {"f0", "a", "b"} <= {r.fr24_id for r in rows}


def test_by_ids_has_no_window_and_batches_of_15(api, budget, now):
    api.add("GET", "/api/flight-summary/light", {"data": []})
    client(api, budget, now).summaries_by_ids([f"id{i}" for i in range(20)])
    assert len(api.requests) == 2
    assert "flight_datetime_from" not in api.params(0)
    assert len(api.params(0)["flight_ids"].split(",")) == 15


def test_diverted_to(api, budget, now):
    api.add("GET", "/api/flight-summary/light", {"data": [DIVERTED]})
    row = client(api, budget, now).summaries_by_ids(["3a1b2d"])[0]
    assert row.diverted_to == "LEZG" and row.ended and row.landed_at.hour == 11
    assert budget.buckets["fr24"].used == 2  # ended flight bills as historical


def test_daily_cap_blocks_call(api, budget, now):
    budget.charge("fr24", 1499)
    with pytest.raises(QuotaExceeded):
        client(api, budget, now).summaries_by_ids(["3a1b2c"])  # worst case 2
    assert api.requests == []


def test_usage_syncs(api, budget, now):
    api.add("GET", "/api/usage", {"data": [{"endpoint": "/api/flight-summary/light",
                                            "request_count": 40, "credits": 300}]})  # fmt: skip
    u = client(api, budget, now).usage()
    assert u.used == 300 and budget.buckets["fr24"].used == 300


def test_windows_are_whole_seconds_and_never_shorter_than_a_minute():
    from app.sources.fr24 import windows

    t = datetime(2026, 12, 1, 22, 17, 36, 12000, tzinfo=UTC)
    out = windows(t, t + timedelta(minutes=30, microseconds=500000), timedelta(minutes=15))
    assert [(a.strftime("%H:%M:%S"), b.strftime("%H:%M:%S")) for a, b in out] == [
        ("22:17:36", "22:32:36"), ("22:32:36", "22:47:36")]  # fmt: skip
    out = windows(t, t + timedelta(minutes=30, seconds=40), timedelta(minutes=15))
    assert out[-1][1].strftime("%H:%M:%S") == "22:48:16"  # 40 s leftover joins the last one
    assert len(out) == 2
