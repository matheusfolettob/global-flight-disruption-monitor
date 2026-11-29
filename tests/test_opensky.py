import pytest

from app.sources.http import QuotaExceeded
from app.sources.opensky import OpenSkyClient, credits_for

TOKEN_PATH = "/auth/realms/opensky-network/protocol/openid-connect/token"
VECTOR = ["3443d1", "VLG24CL ", "Spain", 1764417590, 1764417600, 2.08, 41.3, 3048.0, False,
          128.6, 270.4, -5.08, None, 3100.0, "7700", False, 0, 3]  # fmt: skip


def client(api, budget):
    api.add("POST", TOKEN_PATH, {"access_token": "tok", "expires_in": 1800})
    return OpenSkyClient("id", "secret", budget, transport=api.transport)


def test_credits_by_area():
    assert credits_for((49.7, 3.2, 50.5, 4.6)) == 1
    assert credits_for((40, 0, 48, 10)) == 2
    assert credits_for((27, -19, 62, 33)) == 4
    assert credits_for(None) == 4


def test_states_translates_units_and_filters_airline(api, budget):
    api.add(
        "GET",
        "/api/states/all",
        {"time": 1764417600, "states": [VECTOR, ["abc123", "RYR1", "IE", 1, 1, 0, 0, 0, False,
                                                  0, 0, 0, None, 0, None, False, 0]]},
        headers={"X-Rate-Limit-Remaining": "3990"},
    )  # fmt: skip
    c = client(api, budget)
    states = c.airline_states(["VLG"])
    assert len(states) == 1
    s = states[0]
    assert s.callsign == "VLG24CL" and s.icao24 == "3443d1"
    assert s.altitude_ft == 10000 and s.ground_speed_kt == 250 and s.heading_deg == 270
    assert s.vertical_rate_fpm == -1000 and s.emergency_squawk
    assert api.params() == {}  # world: no area parameters
    assert c.remaining == 3990
    assert budget.buckets["opensky"].used == 10  # synced from the header (4000 - 3990)


def test_bbox_is_sent(api, budget):
    api.add("GET", "/api/states/all", {"states": []})
    client(api, budget).states((27, -19, 62, 33))
    assert api.params() == {"lamin": "27", "lomin": "-19", "lamax": "62", "lomax": "33"}


def test_token_is_reused(api, budget):
    api.add("GET", "/api/states/all", {"states": []})
    c = client(api, budget)
    c.states()
    c.states()
    assert sum(1 for r in api.requests if r.url.path == TOKEN_PATH) == 1


def test_expired_token_is_renewed_once(api, budget):
    api.add("GET", "/api/states/all", None, status=401)
    api.add("GET", "/api/states/all", {"states": []})
    client(api, budget).states()
    assert sum(1 for r in api.requests if r.url.path == TOKEN_PATH) == 2


def test_429_reports_retry_after(api, budget):
    api.add("GET", "/api/states/all", None, 429, {"X-Rate-Limit-Retry-After-Seconds": "3600"})
    with pytest.raises(QuotaExceeded) as exc:
        client(api, budget).states()
    assert exc.value.retry_after == 3600


def test_budget_stops_before_calling(api, budget):
    budget.charge("opensky", 3797)  # 3 left above the 200 reserve
    with pytest.raises(QuotaExceeded):
        client(api, budget).states()
    assert not any(r.url.path == "/api/states/all" for r in api.requests)
