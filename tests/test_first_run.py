"""The first run end to end against recorded responses: no real API is called."""

import json
from datetime import UTC, datetime

from app import first_run
from app.config import Settings
from app.sources.factory import build_sources
from app.sources.models import Airport
from app.sources.routebook import RouteBook, parse
from tests.test_opensky import TOKEN_PATH, VECTOR

BOOK = RouteBook(
    parse("VLG24CL,VLG,24CL,VLG,LEBL-LEMD\n", ["VLG"]),
    {"LEBL": Airport("LEBL", "BCN", None, 41.297, 2.078),
     "LEMD": Airport("LEMD", "MAD", None, 40.472, -3.561)},
)  # fmt: skip

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
ROW = {"h": "3443d1", "la": 41.3, "lo": 2.08, "f": "VLG24CL", "og": False,
       "ra": "2026-11-29T11:59:50Z"}  # fmt: skip


def usage(used):
    return {
        "plan": "Starter (participant)",
        "rateLimitPerMinute": 30,
        "monthlyLimit": 30000,
        "monthlyUsed": used,
        "monthlyRemaining": 30000 - used,
        "periodResetAt": "2026-12-01T00:00:00Z",
        "features": {"geoQueryMaxNm": 250},
    }


def settings():
    return Settings(_env_file=None, opensky_client_id="id", opensky_client_secret="s",
                    wingbits_api_key="w", fr24_api_token="f", aeroapi_key="a")  # fmt: skip


def fake(api):
    api.add("GET", "/v1/account/usage", usage(10))
    api.add("GET", "/v1/account/usage", usage(11))
    api.add("POST", "/v1/flights", [{"alias": "bcn", "data": [ROW]}, {"alias": "mad", "data": []}])
    api.add("POST", TOKEN_PATH, {"access_token": "secret-token", "expires_in": 1800})
    other = ["aaaaaa", "VLG7Q ", "ES", 1, 1, -3.6, 40.4, 1000.0, False, 100, 90, 0, None, 1000,
             "2000", False, 0]  # fmt: skip
    api.add("GET", "/api/states/all", {"states": [VECTOR, other]},
            headers={"X-Rate-Limit-Remaining": "3996"})  # fmt: skip
    api.add("GET", "/api/usage", {"data": [{"endpoint": "x", "credits": 12}]})
    api.add("GET", "/api/flight-summary/light", {"data": [{"fr24_id": "z", "callsign": "VLG7Q",
            "orig_icao": "LEMD", "dest_icao": "LEPA", "flight_ended": False}]})  # fmt: skip
    api.add("GET", "/aeroapi/account/usage", {"total_cost": 0})


def test_full_pass_answers_the_open_questions(api, tmp_path):
    fake(api)
    st = settings()
    report = first_run.run(st, build_sources(st, transport=api.transport), NOW, BOOK)
    a = report.answers
    assert a["wingbits_max_area_nm"] == 250 and a["wingbits_batch_counts_as"] == "1 request"
    assert a["monitored_seen"] == {"opensky_world": 2, "wingbits_two_areas": 1}
    assert a["routes_found"] == "1 of 2 (1 plausible)"
    assert report.steps["wingbits"]["area_side_nm"] == 250
    assert report.steps["fr24"]["asked"] == ["VLG7Q"]
    assert report.steps["fr24"]["found"] == {"VLG7Q": "LEMD-LEPA"}
    assert report.steps["aeroapi"]["key"] == "accepted"
    saved = first_run.save(report, tmp_path)
    text = saved.read_text()
    assert "secret-token" not in text and "[removed]" in text  # token never stored
    data = json.loads(text)
    assert any(e["request"]["path"] == "/states/all" for e in data["exchanges"])


def test_a_failing_source_does_not_stop_the_run(api):
    fake(api)
    api.routes[("GET", "/api/states/all")] = [(500, None, {})]
    st = settings()
    report = first_run.run(st, build_sources(st, transport=api.transport), NOW, BOOK)
    assert "server error" in report.steps["opensky"]["error"]
    assert report.steps["aeroapi"]["key"] == "accepted"


def test_missing_keys_are_skipped(api):
    st = Settings(_env_file=None)
    report = first_run.run(st, build_sources(st, transport=api.transport), NOW, BOOK)
    assert report.steps["wingbits"]["skipped"].startswith("no ")
    assert report.steps["fr24"]["skipped"].startswith("no ")
    assert api.requests == []


def test_nothing_is_called_without_confirmation(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    called = []
    monkeypatch.setattr(first_run, "run", lambda *a, **k: called.append(1))
    assert first_run.main([]) == 1 and called == []
    assert "Nothing was called" in capsys.readouterr().out
