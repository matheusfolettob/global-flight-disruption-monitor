import pytest

from app.sources.http import AuthError
from app.sources.wingbits import WingbitsClient, split_area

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


def test_box_query(api, budget):
    api.add("GET", "/v1/flights", [ROW])
    states = client(api, budget).flights_box(41.3, 2.1, 300, 300)
    assert api.params() == {"by": "box", "la": "41.3", "lo": "2.1", "w": "300", "h": "300",
                            "unit": "nm"}  # fmt: skip
    s = states[0]
    assert s.icao24 == "3443d1" and s.callsign == "VLG24CL" and s.altitude_ft == 10000
    assert budget.buckets["wingbits"].used == 1


def test_split_area_respects_max_size():
    boxes = split_area((27, -19, 62, 33), 300)
    assert all(b["w"] <= 300 and b["h"] <= 300 for b in boxes)
    assert len({b["alias"] for b in boxes}) == len(boxes)
    assert len(boxes) > 1


def test_flights_in_batches_and_dedupes(api, budget):
    older = {**ROW, "ra": "2026-11-29T11:58:00Z", "la": 41.0}
    api.add("POST", "/v1/flights", [{"alias": "r0c0", "data": [ROW]},
                                    {"alias": "r0c1", "data": [older]}])  # fmt: skip
    c = client(api, budget)
    c.max_area_nm = 2000
    states = c.flights_in((40, 0, 42, 4))
    assert len(states) == 1 and states[0].latitude == 41.3  # newest kept
    assert isinstance(api.body(), list) and api.body()[0]["unit"] == "nm"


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


def test_search_and_path(api, budget):
    api.add("GET", "/v1/flights/search", {"flight": ROW})
    api.add("GET", "/v1/flights/3443d1/path", {"flight": {"id": "3443d1", "name": "VLG24CL",
            "path": [{"latitude": 41.4, "longitude": 2.0, "altitude": 9000,
                      "timestamp": 1764417660},
                     {"latitude": 41.3, "longitude": 2.1, "altitude": 10000,
                      "timestamp": 1764417600}]}})  # fmt: skip
    c = client(api, budget)
    assert c.search("VY1234").callsign == "VLG24CL"
    assert api.params() == {"query": "VY1234"}
    track = c.path("3443d1")
    assert [p.altitude_ft for p in track] == [10000, 9000]  # sorted by time


def test_details_batch_and_404(api, budget):
    api.add("POST", "/v1/flights/details", [
        {"icao24": "3443d1", "details": {"icao24": "3443d1", "registration": "EC-MLD",
                                         "typecode": "A320", "operatorIcao": "VLG"}},
        {"icao24": "~800a08", "details": None}])  # fmt: skip
    api.add("GET", "/v1/flights/details/abcdef", {"message": "not found"}, status=404)
    c = client(api, budget)
    out = c.details_batch(["3443d1", "~800a08"])
    assert out["3443d1"].registration == "EC-MLD" and out["~800a08"] is None
    assert c.details("abcdef") is None


def test_refused_key(api, budget):
    api.add("GET", "/v1/flights", {"message": "bad key"}, status=401)
    with pytest.raises(AuthError):
        client(api, budget).flights_radius(41, 2, 50)
