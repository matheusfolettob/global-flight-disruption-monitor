from app.sources.adsblol import AdsbLolClient

ROUTES = [
    {"callsign": "VLG1234", "airline_code": "VLG", "number": "1234",
     "airport_codes": "LEBL-LEMD", "_airport_codes_iata": "BCN-MAD",
     "_airports": [{"icao": "LEBL", "iata": "BCN", "name": "Barcelona", "lat": 41.3, "lon": 2.08},
                   {"icao": "LEMD", "iata": "MAD", "name": "Madrid", "lat": 40.47, "lon": -3.56}],
     "plausible": 1},
    {"callsign": "VLG9999", "airport_codes": "unknown", "_airports": []},
    {"callsign": "VLG77AB", "airport_codes": "LEBL-LEPA-LEMH", "plausible": 0},
]  # fmt: skip


def test_routes_free_and_parsed(api, budget):
    api.add("POST", "/api/0/routeset", ROUTES)
    c = AdsbLolClient(budget, transport=api.transport)
    routes = c.routes([("VLG1234", 41.3, 2.1), ("VLG9999", 41, 2), ("VLG77AB", 39.5, 2.7)])
    assert api.body() == {"planes": [{"callsign": "VLG1234", "lat": 41.3, "lng": 2.1},
                                     {"callsign": "VLG9999", "lat": 41, "lng": 2},
                                     {"callsign": "VLG77AB", "lat": 39.5, "lng": 2.7}]}  # fmt: skip
    r = routes["VLG1234"]
    assert (r.origin.icao, r.destination.icao, r.destination.iata) == ("LEBL", "LEMD", "MAD")
    assert r.flight_number == "VLG1234" and r.plausible is True
    assert "VLG9999" not in routes
    multi = routes["VLG77AB"]
    assert multi.origin.icao == "LEBL" and multi.destination.icao == "LEMH"
    assert [s.icao for s in multi.stops] == ["LEPA"] and multi.plausible is False
    assert budget.buckets["adsblol"].used == 0  # routeset does not use the daily quota


def test_by_callsign_is_metered(api, budget):
    api.add("GET", "/v2/callsign/VLG1234", {"now": 1764417600000, "ac": [
        {"hex": "3443d1", "flight": "VLG1234 ", "lat": 41.3, "lon": 2.1, "alt_baro": 10000,
         "gs": 250.4, "track": 270.2, "baro_rate": -960, "squawk": "1000", "seen_pos": 2.0},
        {"hex": "3443d2", "flight": "VLG1234", "lat": 41.29, "lon": 2.07, "alt_baro": "ground",
         "seen": 1}]})  # fmt: skip
    c = AdsbLolClient(budget, api_key="k", transport=api.transport)
    air, ground = c.by_callsign("VLG1234")
    assert air.altitude_ft == 10000 and air.ground_speed_kt == 250 and air.vertical_rate_fpm == -960
    assert air.observed_at.timestamp() == 1764417598
    assert ground.on_ground and ground.altitude_ft == 0
    assert api.requests[0].headers["x-api-key"] == "k"
    assert budget.buckets["adsblol"].used == 1
