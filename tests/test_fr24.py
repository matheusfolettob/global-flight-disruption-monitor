"""Adapter do Flightradar24 com respostas gravadas (sem chamar a API)."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.providers.base import ProviderError, ProviderRateLimitedError
from app.providers.fr24.client import FR24Client
from app.providers.fr24.provider import Flightradar24Provider, flight_number

NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)

LIVE = [
    {
        "fr24_id": "39a0b1c2",
        "flight": "VY1234",
        "callsign": "VLG1234",
        "lat": 41.6,
        "lon": 1.2,
        "track": 250,
        "alt": 21000,
        "gspeed": 410,
        "vspeed": -900,
        "squawk": "1234",
        "type": "A320",
        "reg": "EC-MLD",
        "timestamp": "2026-11-28T17:59:30Z",
        "source": "ADSB",
        "operating_as": "VLG",
        "painted_as": "VLG",
        "orig_icao": "LEMD",
        "dest_icao": "LEZG",
        "eta": "2026-11-28T18:20:00Z",
    }
]
SUMMARY = {
    "39a0b1c2": {
        "fr24_id": "39a0b1c2",
        "flight": "VY1234",
        "operating_as": "VLG",
        "orig_icao": "LEMD",
        "dest_icao": "LEBL",
        "dest_icao_actual": None,
        "datetime_takeoff": "2026-11-28T17:05:00",
        "flight_ended": False,
    },
    "39a0ffff": {
        "fr24_id": "39a0ffff",
        "flight": "VY2000",
        "operating_as": "VLG",
        "orig_icao": "LEAL",
        "dest_icao": "LEBL",
        "dest_icao_actual": "LERS",
        "datetime_takeoff": "2026-11-28T16:00:00",
        "datetime_landed": "2026-11-28T17:10:00",
        "flight_ended": True,
    },
}


USED = [0]


def make_client(handler):
    return FR24Client(
        "token",
        http=httpx.Client(base_url="https://fr24.test", transport=httpx.MockTransport(handler)),
    )


def recorded(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path.endswith("/live/flight-positions/full"):
            return httpx.Response(200, json={"data": LIVE})
        if path.endswith("/live/flight-positions/light"):
            wanted = request.url.params.get("callsigns", "").split(",")
            if "operating_as" in request.url.params:  # full search, light detail
                wanted = [r["callsign"] for r in LIVE]
            rows = [
                {k: r[k] for k in ("fr24_id", "callsign", "lat", "lon", "track", "alt",
                                    "gspeed", "vspeed", "timestamp")}
                for r in LIVE
                if r["callsign"] in wanted
            ]  # fmt: skip
            return httpx.Response(200, json={"data": rows})
        if path.endswith("/flight-summary/full"):
            ids = request.url.params["flight_ids"].split(",")
            return httpx.Response(200, json={"data": [SUMMARY[i] for i in ids if i in SUMMARY]})
        if path.endswith("/flight-summary/light"):
            if "flight_ids" in request.url.params:
                ids = request.url.params["flight_ids"].split(",")
                return httpx.Response(200, json={"data": [SUMMARY[i] for i in ids if i in SUMMARY]})
            return httpx.Response(200, json={"data": [SUMMARY["39a0b1c2"]]})
        if path.endswith("/usage"):
            return httpx.Response(
                200, json={"data": [{"endpoint": "x", "request_count": 1, "credits": USED[0]}]}
            )
        if path.endswith("/flight-tracks"):
            return httpx.Response(200, json={"data": [{"fr24_id": "x", "tracks": LIVE}]})
        return httpx.Response(404)

    return handler


def test_one_live_positions_call_per_airline_within_the_rate_limit():
    """A combined call cut results short (Azul 2 instead of 20): one call per airline, and
    the client waits instead of passing FR24's 10 requests per minute."""
    calls = []
    client = make_client(recorded(calls))
    waits = []
    clock = [0.0]
    client.clock = lambda: clock[0]
    client.sleep = lambda s: waits.append(s) or clock.__setitem__(0, clock[0] + s)
    client.live_positions([f"A{i:02d}" for i in range(12)])
    assert [c.url.params["operating_as"] for c in calls] == [f"A{i:02d}" for i in range(12)]
    assert len(waits) == 1 and waits[0] > 59  # call 11 waits for the minute to pass
    # FR24 returns 20 flights when no limit is sent: the limit always goes.
    assert all(c.url.params["limit"] == "30000" for c in calls)


def test_light_positions_cost_6_and_take_origin_and_destination_from_the_summary():
    """Positions light (6 credits per flight) carry no airline, origin or destination: the
    airline asked for tags the row and the flight summary light fills the rest."""
    calls = []
    provider = Flightradar24Provider(
        make_client(recorded(calls)), ["VLG"], collection="positions", positions_detail="light"
    )
    (s,) = provider.fetch_snapshots(NOW)
    (live,) = [c for c in calls if "/live/flight-positions/" in c.url.path]
    assert live.url.path.endswith("/light") and live.url.params["operating_as"] == "VLG"
    assert (s.key.airline_code, s.key.origin_icao) == ("VLG", "LEMD")
    assert s.planned_destination_icao == "LEBL"
    assert s.position.altitude_ft == 21000
    assert provider.last_counts["VLG"] == 1
    assert provider.client.total_spent == 6 + 1  # positions light + one summary light


def test_path_headers_and_airline_filter():
    calls = []
    client = make_client(recorded(calls))
    client.live_positions(["VLG"])
    assert calls[0].url.path == "/api/live/flight-positions/full"
    assert calls[0].url.params["operating_as"] == "VLG"
    assert calls[0].headers["Authorization"] == "Bearer token"
    assert calls[0].headers["Accept-Version"] == "v1"


def test_live_flight_with_changed_destination_becomes_snapshot():
    provider = Flightradar24Provider(make_client(recorded([])), ["VLG"], collection="positions")
    (s,) = provider.fetch_snapshots(NOW)
    assert (s.key.airline_code, s.key.flight_number, s.key.origin_icao) == ("VLG", "1234", "LEMD")
    assert s.key.operational_date.isoformat() == "2026-11-28"
    # Destino planejado do resumo; o ao vivo mostra outro: o motor trata como diversão (D9).
    assert s.planned_destination_icao == "LEBL"
    assert s.reported_destination_icao == "LEZG"
    assert s.provider_reports_diversion is None
    assert s.position.altitude_ft == 21000 and not s.position.on_ground
    assert s.actual_arrival_at is None
    # Card details, straight from the same live call (no extra credits).
    assert (s.callsign, s.registration, s.aircraft_type, s.squawk) == (
        "VLG1234",
        "EC-MLD",
        "A320",
        "1234",
    )


def test_flight_that_left_live_list_is_followed_until_landing():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"], collection="positions")
    provider._last_live["39a0ffff"] = NOW.replace(hour=17)
    snapshots = {s.external_ref.external_id: s for s in provider.fetch_snapshots(NOW)}
    calls = [c for c in calls if not c.url.path.endswith("/usage")]
    landed = snapshots["39a0ffff"]
    assert landed.actual_arrival_icao == "LERS"
    assert landed.actual_arrival_at == datetime(2026, 11, 28, 17, 10, tzinfo=UTC)
    assert landed.position is None
    # Uma chamada ao vivo e uma de resumo (os dois voos cabem num lote de 15).
    assert len(calls) == 2


def test_errors_are_translated():
    for status, error in (
        (401, ProviderError),
        (402, ProviderError),
        (429, ProviderRateLimitedError),
    ):
        client = make_client(lambda r, s=status: httpx.Response(s))
        with pytest.raises(error):
            client.live_positions(["VLG"])


def test_flight_number_from_flight_or_callsign():
    assert flight_number({"flight": "VY1234"}, "VLG") == "1234"
    assert flight_number({"flight": None, "callsign": "VLG24CL"}, "VLG") == "24CL"
    assert flight_number({"flight": None, "callsign": "IBE123"}, "VLG") is None


def test_day_report_lists_diversions(monkeypatch, capsys):
    from datetime import date, timedelta

    from app.providers.fr24 import day_report

    rows = [
        {"fr24_id": "a", "flight": "VY1000", "orig_icao": "LEMD", "dest_icao": "LEBL",
         "dest_icao_actual": "LEGE", "flight_ended": True},
        {"fr24_id": "b", "flight": "VY1001", "orig_icao": "LEMD", "dest_icao": "LEBL",
         "dest_icao_actual": "LEBL", "flight_ended": True},
    ]  # fmt: skip
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/count"):
            first = "T00:00:00" in request.url.params["flight_datetime_from"]
            return httpx.Response(200, json={"record_count": 2 if first else 0})
        if request.url.path.endswith("/usage"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": rows})

    http = httpx.Client(base_url="https://fr24.test", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(day_report, "FR24Client", lambda token: FR24Client(token, http=http))
    monkeypatch.setattr(day_report, "_iata", lambda icao: {"LEGE": "GRO"}.get(icao, icao))
    monkeypatch.setenv("FR24_API_TOKEN", "x")
    day_report.get_settings.cache_clear()
    yesterday = (date.today() - timedelta(1)).isoformat()
    assert day_report.main(["--date", yesterday, "--to", "BCN", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Flights found: 2. Estimated cost: about 15 credits." in out
    assert "Diversions: 1." in out and "landed at GRO" in out
    assert seen.count("/api/flight-summary/light") == 1
    day_report.get_settings.cache_clear()


def test_summary_mode_finds_flights_and_follows_known_ones():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"])
    provider._rows["39a0ffff"] = {**SUMMARY["39a0ffff"], "flight_ended": False}
    snapshots = {s.external_ref.external_id: s for s in provider.fetch_snapshots(NOW)}
    paths = [c.url.path for c in calls]
    assert paths == ["/api/usage", "/api/flight-summary/light", "/api/flight-summary/light"]
    window = calls[1].url.params
    assert window["operating_as"] == "VLG" and window["flight_datetime_to"] == "2026-11-28T18:00:00"
    assert calls[2].url.params["flight_ids"] == "39a0ffff"
    assert snapshots["39a0b1c2"].position is None
    assert snapshots["39a0ffff"].actual_arrival_icao == "LERS"
    # The landed flight is no longer followed; the live one is.
    assert set(provider._rows) == {"39a0b1c2"}
    # 1 credit for the live flight, 2 for the one that ended (FR24 bills it as historical).
    assert provider.client.estimated_credits_24h() == 3


def test_resume_skips_the_four_hour_look_back():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"])
    provider.resume(NOW - timedelta(minutes=15), {"39a0ffff"})
    provider.fetch_snapshots(NOW)
    window = calls[1].url.params
    # Discovery continues from the last run (minus 5 min overlap), not 4 h back.
    assert window["flight_datetime_from"] == "2026-11-28T17:40:00"
    assert calls[2].url.params["flight_ids"] == "39a0ffff"
    assert provider.last_window_end == NOW


def test_daily_credit_cap_pauses_collection():
    USED[0] = 15000
    try:
        provider = Flightradar24Provider(make_client(recorded([])), ["VLG"], daily_credit_cap=15000)
        with pytest.raises(ProviderError, match="credit cap"):
            provider.fetch_snapshots(NOW)
        assert provider.credits_24h == 15000
    finally:
        USED[0] = 0


def test_cap_keeps_the_last_known_total_when_usage_fails(monkeypatch):
    from app.providers.base import ProviderRateLimitedError

    provider = Flightradar24Provider(make_client(recorded([])), ["VLG"], daily_credit_cap=15000)
    provider.last_reported = 15200  # seeded by the worker from the database after a restart

    def refuse():
        raise ProviderRateLimitedError("FR24 429")

    monkeypatch.setattr(provider.client, "credits_used_24h", refuse)
    with pytest.raises(ProviderError, match="credit cap"):
        provider.fetch_snapshots(NOW)
    assert provider.credits_24h == 15200 and provider.reported_fresh is False


def test_credit_meter_whenever_there_is_a_token(monkeypatch):
    from app.api import credits
    from app.core.config import Settings

    no_token = Settings(_env_file=None, fr24_api_token="")
    assert credits.fr24_credits_24h(no_token) is None
    assert credits.fr24_credits_note(no_token) == "No FR24_API_TOKEN in .env"
    monkeypatch.setattr(credits, "_cache", {})  # fresh cache for this test
    monkeypatch.setattr(credits, "_errors", {})
    import app.providers.fr24.client as client_mod

    monkeypatch.setattr(client_mod.FR24Client, "credits_used", lambda self, period: 1234)
    # Any provider: the meter follows the token, not the collection method.
    for provider in ("flightradar24", "simulator"):
        monkeypatch.setattr(credits, "_cache", {})
        settings = Settings(_env_file=None, provider=provider, fr24_api_token="x")
        assert credits.fr24_credits_24h(settings) == 1234
        assert credits.fr24_credits_month(settings) == 1234
        assert credits.fr24_credits_note(settings) is None


def test_credit_meter_says_why_when_usage_fails(monkeypatch):
    import app.providers.fr24.client as client_mod
    from app.api import credits
    from app.core.config import Settings

    monkeypatch.setattr(credits, "_cache", {})
    monkeypatch.setattr(credits, "_errors", {})

    def fail(self, period):
        raise ProviderError("token refused (401)")

    monkeypatch.setattr(client_mod.FR24Client, "credits_used", fail)
    settings = Settings(_env_file=None, fr24_api_token="x")
    assert credits.fr24_credits_24h(settings) is None
    assert "token refused" in credits.fr24_credits_note(settings)


def test_suspects_mode_only_rereads_flights_with_open_events():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"], follow="suspects")
    provider._rows["39a0ffff"] = {**SUMMARY["39a0ffff"], "flight_ended": False}
    snapshots = provider.fetch_snapshots(NOW)
    # No follow-up call: the known flight is reused from the cache, at no cost.
    assert [c.url.path for c in calls] == ["/api/usage", "/api/flight-summary/light"]
    assert {s.external_ref.external_id for s in snapshots} == {"39a0b1c2", "39a0ffff"}
    provider.watch = {"39a0ffff"}
    provider.fetch_snapshots(NOW)
    assert calls[-1].url.params["flight_ids"] == "39a0ffff"


def test_full_search_reads_each_summary_once_and_follows_suspects_every_minute():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"], collection="positions")
    provider.fetch_snapshots(NOW)
    provider.fetch_snapshots(NOW + timedelta(minutes=15))
    paths = [c.url.path for c in calls if not c.url.path.endswith("/usage")]
    # Positions every cycle; the summary of the new flight only once.
    assert paths == [
        "/api/live/flight-positions/full",
        "/api/flight-summary/light",
        "/api/live/flight-positions/full",
    ]
    calls.clear()
    spent = provider.client.estimated_credits_24h()
    provider.fast_ids = {"39a0b1c2"}
    (s,) = provider.fetch_snapshots(NOW + timedelta(minutes=16))
    assert [c.url.path for c in calls] == [
        "/api/live/flight-positions/light",
        "/api/flight-summary/light",
    ]
    assert calls[0].url.params["callsigns"] == "VLG1234"
    assert s.position is not None and s.key.origin_icao == "LEMD"
    # Positions light 6 + summary light 1 (live).
    assert provider.client.estimated_credits_24h() - spent == 7


def test_extra_search_of_one_airline_does_not_treat_other_flights_as_landed():
    calls = []
    provider = Flightradar24Provider(make_client(recorded(calls)), ["VLG"], collection="positions")
    provider.fetch_snapshots(NOW)
    assert provider.last_counts == {"VLG": 1}
    calls.clear()
    provider.airlines = ["VLG", "IBE"]
    provider.extra_airlines = ["IBE"]
    provider.fetch_snapshots(NOW + timedelta(minutes=2))
    paths = [c.url.path for c in calls if not c.url.path.endswith("/usage")]
    # Only IBE searched; the Vueling flight is not read again as if it had left the feed.
    assert paths == ["/api/live/flight-positions/full"]
    assert calls[-1].url.params["operating_as"] == "IBE"
    assert provider.last_counts == {"VLG": 1, "IBE": 0}


def test_cycle_credits_are_the_sum_of_all_calls():
    provider = Flightradar24Provider(make_client(recorded([])), ["VLG"], collection="positions")
    before = provider.credits_spent_total
    provider.fetch_snapshots(NOW)
    # Positions full 8 (1 flight) + summary light 1 (live): 9, not just the last call's 1.
    assert provider.credits_spent_total - before == 9
    assert provider.client.last_cost == 1
