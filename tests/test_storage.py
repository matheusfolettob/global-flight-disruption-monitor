"""Storage on SQLite (same SQL as Postgres for what the app uses); no server needed."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from app.detection.models import Basis, Evidence, Kind, State
from app.sources.budget import Budget
from app.sources.models import AircraftState, Airport, Route
from app.storage import airports as airports_loader
from app.storage import repo
from app.storage.tables import Base

T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
ROUTE = Route("VLG24CL", "routebook", Airport("LEBL"), Airport("LEMD"), airline_icao="VLG",
              flight_number="VLG1234", plausible=True)  # fmt: skip


def state(minute, lat=41.3, on_ground=False, source="opensky"):
    return AircraftState(source, "3443d1", "VLG24CL", lat, 2.0, T0 + timedelta(minutes=minute),
                         on_ground, 30000, 420, 270, -500, "1000")  # fmt: skip


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_flight_created_once_and_route_filled_once(session):
    first = repo.upsert_flight(session, state(0), None)
    assert first.destination_icao is None
    again = repo.upsert_flight(session, state(2), ROUTE)
    assert again.id == first.id and again.destination_icao == "LEMD"
    other = Route("VLG24CL", "fr24", Airport("LEBL"), Airport("LEPA"))
    assert repo.upsert_flight(session, state(4), other).destination_icao == "LEMD"
    assert repo.utc(again.last_seen) == T0 + timedelta(minutes=4)
    known = repo.known_routes(session, ["VLG24CL", "VLG9"], T0)
    assert list(known) == ["VLG24CL"] and known["VLG24CL"].flight_number == "VLG1234"


def test_positions_are_not_duplicated_and_come_back_in_order(session):
    flight = repo.upsert_flight(session, state(0), ROUTE)
    assert repo.add_positions(session, flight.id, [state(4), state(0), state(2)]) == 3
    assert repo.add_positions(session, flight.id, [state(4), state(6)]) == 1
    track = repo.recent_track(session, flight, T0 + timedelta(minutes=2))
    assert [p.observed_at.minute for p in track] == [2, 4, 6]
    assert track[0].observed_at.tzinfo is not None and track[0].vertical_rate_fpm == -500


def test_prune_keeps_flights_with_events(session):
    a = repo.upsert_flight(session, state(0), ROUTE)
    b_state = AircraftState("opensky", "aaa", "VLG9", 41, 2, T0, False)
    b = repo.upsert_flight(session, b_state, None)
    repo.add_positions(session, a.id, [state(0)])
    repo.add_positions(session, b.id, [b_state])
    repo.save_event(session, a.id, _event(), ("opened",), T0)
    assert repo.prune_positions(session, T0 + timedelta(days=8)) == 1
    assert repo.counts(session)["positions"] == 1


def _event(**kw):
    from app.detection.models import Event

    base = dict(
        callsign="VLG24CL", origin_icao="LEBL", planned_destination_icao="LEMD",
        state=State.POSSIBLE, kind=Kind.DIVERSION, opened_at=T0, last_data_at=T0,
        airport_icao="LEZG", basis=Basis.INFERRED, confidence=0.7, flight_number="VLG1234",
        evidence=(Evidence("receding", T0, "Moving away from MAD", "LEZG", "opensky"),),
    )  # fmt: skip
    base.update(kw)
    return Event(**base)


def test_event_round_trip_and_history(session):
    flight = repo.upsert_flight(session, state(0), ROUTE)
    ev = _event()
    repo.save_event(session, flight.id, ev, ("opened possible",), T0)
    assert repo.event_for(session, flight.id) == ev
    confirmed = _event(state=State.CONFIRMED, basis=Basis.PROVIDER, confidence=1.0,
                       confirmed_at=T0 + timedelta(minutes=5))  # fmt: skip
    row = repo.save_event(session, flight.id, confirmed, ("confirmed",), T0 + timedelta(minutes=5))
    repo.save_event(session, flight.id, confirmed, (), T0 + timedelta(minutes=7))  # no change
    assert [h["state"] for h in row.history] == ["possible", "confirmed"]
    assert repo.event_for(session, flight.id) == confirmed
    assert [e.callsign for _, e in repo.open_events(session)] == ["VLG24CL"]
    closed = _event(state=State.CLOSED, closed_at=T0 + timedelta(hours=4))
    repo.save_event(session, flight.id, closed, ("closed",), T0 + timedelta(hours=4))
    assert repo.open_events(session) == []
    assert len(repo.recent_events(session, T0 - timedelta(days=1))) == 1


def test_budget_survives_a_restart(session):
    clock = lambda: T0  # noqa: E731
    b = Budget(clock=clock)
    b.add("fr24", "credits", 1500, "day")
    b.charge("fr24", 40)
    repo.save_budget(session, b, T0)
    fresh = Budget(clock=clock)
    fresh.add("fr24", "credits", 1500, "day")
    repo.load_budget(session, fresh)
    assert fresh.buckets["fr24"].used == 40
    next_day = Budget(clock=lambda: T0 + timedelta(days=1))
    next_day.add("fr24", "credits", 1500, "day")
    repo.load_budget(session, next_day)
    assert next_day.buckets["fr24"].used == 0
    assert repo.usage_rows(session)[0].used == 40


CSV = """id,ident,type,name,latitude_deg,longitude_deg,elevation_ft,continent,iso_country,iso_region,municipality,scheduled_service,icao_code,iata_code,gps_code,local_code,home_link,wikipedia_link,keywords
1,LEBL,large_airport,Barcelona El Prat,41.297,2.078,12,EU,ES,ES-CT,Barcelona,yes,LEBL,BCN,LEBL,,,,
2,LEZG,medium_airport,Zaragoza,41.666,-1.041,863,EU,ES,ES-AR,Zaragoza,yes,LEZG,ZAZ,LEZG,,,,
3,ES-0001,small_airport,Some strip,41.1,1.1,100,EU,ES,ES-CT,,no,,,,,,,
4,XX12,heliport,Helipad,41.2,1.2,0,EU,ES,ES-CT,,no,,,XX12,,,,
"""


def test_airport_loader_keeps_large_and_medium_with_icao(session):
    assert airports_loader.load(session, CSV) == 2
    loaded = repo.airports(session)
    assert set(loaded) == {"LEBL", "LEZG"} and loaded["LEZG"].iata == "ZAZ"
    assert airports_loader.load(session, CSV) == 2  # reload replaces, no duplicates


def test_migration_builds_the_same_schema(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    run = [sys.executable, "-m", "alembic", "-x", f"url={url}"]
    subprocess.run([*run, "upgrade", "head"], check=True, capture_output=True)
    check = subprocess.run([*run, "check"], capture_output=True, text=True)
    assert check.returncode == 0, check.stdout + check.stderr
    tables = set(inspect(create_engine(url)).get_table_names())
    assert {"airports", "flights", "positions", "events", "source_usage"} <= tables
