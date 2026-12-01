import pytest

from app.sources.http import AuthError
from app.sources.wingbits import WingbitsClient

ROW = {"h": "3443D1", "la": 41.3, "lo": 2.08, "f": "VLG24CL", "th": 270, "ab": 10000,
       "gs": 250, "og": False, "sq": "1000", "ra": "2026-11-29T11:59:50Z", "c": "A3"}  # fmt: skip
USAGE = {"plan": "Participant Starter", "rateLimitPerMinute": 30, "monthlyLimit": 30000,
         "monthlyUsed": 120, "monthlyRemaining": 29880,
         "periodResetAt": "2026-12-01T00:00:00Z", "features": {"geoQueryMaxNm": 300}}  # fmt: skip


def client(api, budget):
    return WingbitsClient("key", budget, transport=api.transport)


def test_usage_sets_limits_and_syncs_budget(api, budget):
    api.add("GET", "/v1/account/usage", USAGE)
    c = client(api, budget)
    u = c.usage()
    assert u.remaining == 29880 and u.extra["max_area_nm"] == 300
    assert c.max_area_nm == 300 and c.limiter.per_minute == 30
    assert budget.buckets["wingbits"].used == 120
    assert api.requests[0].headers["x-api-key"] == "key"


def test_batch_is_one_request_per_80_areas(api, budget):
    older = {**ROW, "ra": "2026-11-29T11:58:00Z", "la": 41.0}
    api.add("POST", "/v1/flights", [{"alias": "r0c0", "data": [ROW]},
                                    {"alias": "r0c1", "data": [older]}])  # fmt: skip
    areas = [{"alias": f"r0c{i}", "by": "box", "la": 41, "lo": 2, "w": 150, "h": 150,
              "unit": "nm"} for i in range(81)]  # fmt: skip
    out = client(api, budget).flights_batch(areas)
    assert len(api.requests) == 2 and len(api.body(0)) == 80 and len(api.body(1)) == 1
    s = out["r0c0"][0]
    assert s.icao24 == "3443d1" and s.callsign == "VLG24CL" and s.altitude_ft == 10000
    assert budget.buckets["wingbits"].used == 2


def test_flight_reads_autopilot_fields(api, budget):
    api.add("GET", "/v1/flights/3443d1", {"flight": {**ROW, "nam": 6000, "nh": 145,
                                                     "br": -1500, "em": "general",
                                                     "nm": ["autopilot", "vnav"]}})  # fmt: skip
    state, ap = client(api, budget).flight("3443d1")
    assert state.vertical_rate_fpm == -1500
    assert ap.selected_altitude_ft == 6000 and ap.selected_heading_deg == 145
    assert ap.emergency == "general" and ap.nav_modes == ("autopilot", "vnav")


def test_flight_no_longer_live(api, budget):
    api.add("GET", "/v1/flights/3443d1", {"flight": None, "hexId": "3443d1",
                                          "lastPosition": {"la": 41, "lo": 2}})  # fmt: skip
    assert client(api, budget).flight("3443d1") == (None, None)


def test_path_sorted_by_time(api, budget):
    api.add("GET", "/v1/flights/3443d1/path", {"flight": {"id": "3443d1", "name": "VLG24CL",
            "path": [{"latitude": 41.4, "longitude": 2.0, "altitude": 9000,
                      "timestamp": 1764417660},
                     {"latitude": 41.3, "longitude": 2.1, "altitude": 10000,
                      "timestamp": 1764417600}]}})  # fmt: skip
    track = client(api, budget).path("3443d1")
    assert [p.altitude_ft for p in track] == [10000, 9000]


def test_refused_key(api, budget):
    api.add("POST", "/v1/flights", {"message": "bad key"}, status=401)
    with pytest.raises(AuthError):
        client(api, budget).flights_batch([{"alias": "a", "by": "radius", "la": 41, "lo": 2,
                                            "rad": 50, "unit": "nm"}])  # fmt: skip
