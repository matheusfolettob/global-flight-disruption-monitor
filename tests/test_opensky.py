"""OpenSky positions for the hybrid method (no network: httpx MockTransport)."""

import os
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from app.alerts.live_positions import opensky_allowed
from app.domain.models import FlightKey
from app.providers.opensky.client import (
    OpenSkyClient,
    credits_per_call,
    positions_by_callsign,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
STATE = [
    "345123",
    "VLG24CL ",
    "Spain",
    1764331190,
    1764331195,
    2.1,
    41.3,
    10000.0,
    False,
    230.0,
    45.4,
    -5.0,
    None,
    10050.0,
    None,
    False,
    0,
]


def _http(remaining: str = "3996", status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if "token" in str(request.url):
            return httpx.Response(200, json={"access_token": "abc", "expires_in": 1800})
        assert request.headers["Authorization"] == "Bearer abc"
        return httpx.Response(
            status, json={"states": [STATE]}, headers={"X-Rate-Limit-Remaining": remaining}
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_credits_per_call_by_box_area():
    assert credits_per_call(40, 0, 45, 5) == 1
    assert credits_per_call(27, -19, 62, 33) == 4


def test_client_reads_states_and_credits_left():
    client = OpenSkyClient("id", "secret", http=_http("3996"))
    states = client.states((27, -19, 62, 33))
    assert client.remaining == 3996
    pos = positions_by_callsign(states, ["VLG"])["VLG24CL"]
    assert (pos.latitude, pos.longitude) == (41.3, 2.1)
    assert pos.altitude_ft == 32808 and pos.ground_speed_kt == 447 and pos.heading_deg == 45
    assert positions_by_callsign(states, ["RYR"]) == {}


def test_client_marks_zero_left_when_rate_limited():
    from app.providers.base import ProviderRateLimitedError

    client = OpenSkyClient("id", "secret", http=_http(status=429))
    with pytest.raises(ProviderRateLimitedError):
        client.states((27, -19, 62, 33))
    assert client.remaining == 0


def test_daily_reserve_pauses_positions():
    assert opensky_allowed(None, None, NOW, 4, 200)
    assert opensky_allowed(204, NOW, NOW, 4, 200)
    assert not opensky_allowed(203, NOW, NOW, 4, 200)
    # A count from yesterday (UTC) no longer applies: OpenSky resets at 00:00 UTC.
    assert opensky_allowed(0, NOW - timedelta(days=1), NOW, 4, 200)


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
def test_hybrid_cycle_stores_positions_and_credits_left():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, select, text
    from sqlalchemy.orm import Session

    from app.alerts.live_positions import run_opensky_cycle
    from app.repositories import models as m
    from app.repositories import runtime

    url = os.environ["TEST_DATABASE_URL"]
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    try:
        with Session(engine, expire_on_commit=False) as session:
            bcn = m.Airport(
                icao_code="LEBL", iata_code="BCN", name="Barcelona", latitude=41.3, longitude=2.08
            )
            session.add(bcn)
            session.flush()
            flight = m.Flight(
                airline_code="VLG",
                flight_number="24CL",
                operational_date=date(2026, 11, 28),
                origin_airport_id=bcn.id,
            )
            session.add(flight)
            session.commit()
            key = FlightKey(
                airline_code="VLG",
                flight_number="24CL",
                operational_date=date(2026, 11, 28),
                origin_icao="LEBL",
            )
            client = OpenSkyClient("id", "secret", http=_http("3990"))
            n = run_opensky_cycle(
                session, client, {"VLG24CL": key}, ["VLG"], (27, -19, 62, 33), 200, NOW
            )
            assert n == 1
            assert session.scalar(select(m.FlightPosition.flight_id)) == flight.id
            assert runtime.opensky_remaining(session) == (3990, NOW)
            # Below the reserve: skipped without calling OpenSky.
            runtime.set_value(session, runtime.OPENSKY_REMAINING, "150")
            session.commit()
            assert (
                run_opensky_cycle(session, client, {}, ["VLG"], (27, -19, 62, 33), 200, NOW) is None
            )
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE providers, airports, runtime_settings CASCADE"))
        engine.dispose()


def test_client_renews_token_once_on_401():
    calls = {"token": 0, "states": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "token" in str(request.url):
            calls["token"] += 1
            return httpx.Response(200, json={"access_token": "abc", "expires_in": 1800})
        calls["states"] += 1
        if calls["states"] == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"states": [STATE]})

    client = OpenSkyClient(
        "id", "secret", http=httpx.Client(transport=httpx.MockTransport(handler))
    )
    assert len(client.states((27, -19, 62, 33))) == 1
    assert calls == {"token": 2, "states": 2}
