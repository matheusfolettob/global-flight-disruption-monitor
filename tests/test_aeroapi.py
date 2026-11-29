import pytest

from app.sources.aeroapi import AeroApiClient
from app.sources.http import QuotaExceeded

FLIGHT = {"fa_flight_id": "VLG1234-1764400000-schedule-0001", "ident": "VLG1234",
          "ident_icao": "VLG1234", "ident_iata": "VY1234", "registration": "EC-MLD",
          "origin": {"code": "LEBL", "code_icao": "LEBL", "code_iata": "BCN"},
          "destination": {"code": "LEZG", "code_icao": "LEZG", "code_iata": "ZAZ"},
          "diverted": True, "cancelled": False, "status": "Diverted",
          "actual_off": "2026-11-29T10:05:00Z", "actual_on": "2026-11-29T11:40:00Z"}  # fmt: skip
EARLIER = {**FLIGHT, "fa_flight_id": "x-0", "diverted": False, "actual_off": "2026-11-28T10:05:00Z"}


def client(api, budget):
    return AeroApiClient("key", budget, transport=api.transport)


def test_current_flight_and_cost(api, budget):
    api.add("GET", "/aeroapi/flights/VY1234", {"flights": [EARLIER, FLIGHT], "num_pages": 1})
    f = client(api, budget).current_flight("VY1234")
    assert f.diverted and f.destination_icao == "LEZG" and f.ident_iata == "VY1234"
    assert api.params() == {"ident_type": "designator", "max_pages": "1"}
    assert api.requests[0].headers["x-apikey"] == "key"
    assert budget.buckets["aeroapi"].used == pytest.approx(0.005)


def test_track_altitude_in_feet(api, budget):
    api.add("GET", f"/aeroapi/flights/{FLIGHT['fa_flight_id']}/track", {"positions": [
        {"latitude": 41.6, "longitude": -0.9, "altitude": 85, "groundspeed": 240,
         "heading": 290, "timestamp": "2026-11-29T11:20:00Z"}]})  # fmt: skip
    p = client(api, budget).track(FLIGHT["fa_flight_id"])[0]
    assert p.altitude_ft == 8500 and p.ground_speed_kt == 240
    assert budget.buckets["aeroapi"].used == pytest.approx(0.012)


def test_monthly_cap(api, budget):
    budget.charge("aeroapi", 4.498)
    with pytest.raises(QuotaExceeded):
        client(api, budget).flights("VY1234")


def test_usage_syncs(api, budget):
    api.add("GET", "/aeroapi/account/usage", {"total_calls": 12, "total_pages": 12,
                                              "total_cost": 0.06})  # fmt: skip
    assert client(api, budget).usage().used == 0.06
    assert budget.buckets["aeroapi"].used == pytest.approx(0.06)
