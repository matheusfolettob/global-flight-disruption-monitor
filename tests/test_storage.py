"""Storage on SQLite (same SQL as Postgres for what the app uses); no server needed."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from app.detection.models import Basis, Event, Evidence, Kind, State
from app.sources.budget import Budget
from app.sources.models import AircraftState, FlightSummary
from app.storage import airports as airports_loader
from app.storage import repo
from app.storage.tables import Base, FlightRow

T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)


def summary(fr24_id="z1", reg="EC-MLD", orig="LEMD", dest="LEBL", first_seen=T0, **kw):
    return FlightSummary(fr24_id=fr24_id, callsign="VLG2001", flight="VY2001",
                         operating_as="VLG", registration=reg, aircraft_type="A320",
                         icao24="3443d1", origin_icao=orig, planned_destination_icao=dest,
                         actual_destination_icao=kw.get("actual"), takeoff_at=kw.get("takeoff"),
                         landed_at=kw.get("landed"), first_seen=first_seen,
                         last_seen=first_seen, ended=bool(kw.get("landed")))  # fmt: skip


def state(minute, lat=41.3, on_ground=False):
    return AircraftState("wingbits", "3443d1", "VLG2001", lat, 2.0, T0 + timedelta(minutes=minute),
                         on_ground, 30000, 420, 270, -500, "1000")  # fmt: skip


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_listing_adds_new_flights_and_updates_known_ones(session):
    assert repo.upsert_summaries(session, [summary()], "VLG", T0) == 1
    later = summary(takeoff=T0 + timedelta(minutes=10))
    assert repo.upsert_summaries(session, [later, summary("z2", first_seen=T0)], "VLG", T0) == 1
    f = session.scalar(select(FlightRow).where(FlightRow.fr24_id == "z1"))
    assert repo.utc(f.takeoff_at) == T0 + timedelta(minutes=10) and f.registration == "EC-MLD"
    assert f.service_date == T0.date() and f.airline_icao == "VLG"
    repo.apply_summary(f, summary(takeoff=None))  # a missing value never erases a known one
    assert f.takeoff_at is not None
    route = repo.route_of(f)
    assert (route.origin.icao, route.destination.icao, route.fr24_id) == ("LEMD", "LEBL", "z1")


def test_next_leg_of_the_same_aircraft(session):
    repo.upsert_summaries(session, [
        summary("a", orig="LEMD", dest="LEBL", first_seen=T0),
        summary("b", orig="LEBL", dest="LEPA", first_seen=T0 + timedelta(hours=2)),
        summary("c", reg="EC-OTH", orig="LEBL", dest="LEMD", first_seen=T0 + timedelta(hours=1)),
        summary("d", orig="LEPA", dest="LEBL", first_seen=T0 + timedelta(hours=40)),
    ], "VLG", T0)  # fmt: skip
    flights = {f.fr24_id: f for f in session.scalars(select(FlightRow))}
    nxt = repo.next_legs(session, [flights["a"], flights["b"]], timedelta(hours=30))
    assert nxt[flights["a"].id].fr24_id == "b"  # not c (other aircraft)
    assert flights["b"].id not in nxt  # d is 38 hours later: too far


def test_positions_are_not_duplicated_and_come_back_in_order(session):
    repo.upsert_summaries(session, [summary()], "VLG", T0)
    f = session.scalar(select(FlightRow))
    run = repo.start_run(session, "snapshot", T0)
    assert repo.add_positions(session, f.id, [state(2), state(0)], "snapshot", run.id) == 2
    assert repo.add_positions(session, f.id, [state(2)], "snapshot", run.id) == 0
    assert repo.add_positions(session, f.id, [state(2)], "path", run.id) == 1  # other kind
    track = repo.track(session, f, T0)
    assert [p.observed_at.minute for p in track] == [0, 2]  # path left out of detection
    assert repo.last_position(session, f, before=T0 + timedelta(minutes=1)).observed_at == T0
    assert repo.seen_in_runs(session, [run.id]) == {f.id: {run.id}}


def test_watch_opens_once_and_ends(session):
    repo.upsert_summaries(session, [summary()], "VLG", T0)
    f = session.scalar(select(FlightRow))
    w, opened = repo.start_watch(session, f.id, "receding", "x", T0)
    assert opened
    w2, opened = repo.start_watch(session, f.id, "low", "y", T0 + timedelta(minutes=15))
    assert not opened and w2.id == w.id and w2.detail == "y"
    repo.end_watch(w, "clear", T0 + timedelta(hours=1))
    assert repo.active_watches(session) == []


def test_listing_cursor_keeps_the_progress_of_a_failed_listing(session):
    assert repo.listing_cursor(session) is None
    good = repo.start_run(session, "listing", T0)
    good.stats = {"until": (T0 - timedelta(minutes=10)).isoformat()}
    halfway = repo.start_run(session, "listing", T0 + timedelta(minutes=30))
    halfway.ok, halfway.stats = False, {"until": (T0 + timedelta(minutes=5)).isoformat()}
    crashed = repo.start_run(session, "listing", T0 + timedelta(minutes=60))
    crashed.ok, crashed.stats = False, {}
    session.flush()
    assert repo.listing_cursor(session) == T0 + timedelta(minutes=5)


def test_prune_keeps_flights_with_events(session):
    repo.upsert_summaries(session, [summary(), summary("z2")], "VLG", T0)
    a, b = session.scalars(select(FlightRow).order_by(FlightRow.id)).all()
    old = [state(-60 * 24 * 20)]
    repo.add_positions(session, a.id, old, "snapshot", None)
    repo.add_positions(session, b.id, old, "snapshot", None)
    ev = Event("VLG2001", "LEMD", "LEBL", State.POSSIBLE, Kind.DIVERSION, T0, T0)
    repo.save_event(session, b.id, ev, ("opened",), T0)
    assert repo.prune_positions(session, T0) == 1


def _event(**kw):
    base = dict(callsign="VLG2001", origin_icao="LEMD", planned_destination_icao="LEBL",
                state=State.POSSIBLE, kind=Kind.DIVERSION, opened_at=T0, last_data_at=T0,
                airport_icao="LEZG", basis=Basis.INFERRED, confidence=0.7,
                evidence=(Evidence("receding", T0, "Moving away", "LEZG", "wingbits"),))  # fmt: skip
    return Event(**{**base, **kw})


def test_event_round_trip_and_history(session):
    repo.upsert_summaries(session, [summary()], "VLG", T0)
    flight = session.scalar(select(FlightRow))
    ev = _event()
    repo.save_event(session, flight.id, ev, ("opened possible",), T0)
    assert repo.event_of(repo.event_row(session, flight.id)) == ev
    confirmed = _event(state=State.CONFIRMED, basis=Basis.PROVIDER, confidence=1.0,
                       confirmed_at=T0 + timedelta(minutes=5))  # fmt: skip
    row = repo.save_event(session, flight.id, confirmed, ("confirmed",), T0 + timedelta(minutes=5))
    repo.save_event(session, flight.id, confirmed, (), T0 + timedelta(minutes=7))  # no change
    assert [h["state"] for h in row.history] == ["possible", "confirmed"]
    assert repo.open_event_flights(session) == [flight.id]
    closed = _event(state=State.CLOSED, closed_at=T0 + timedelta(hours=4))
    repo.save_event(session, flight.id, closed, ("closed",), T0 + timedelta(hours=4))
    assert repo.open_event_flights(session) == []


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
    assert {
        "airports",
        "flights",
        "positions",
        "watches",
        "events",
        "runs",
        "closure_days",
        "closure_flights",
        "source_usage",
    } <= tables
