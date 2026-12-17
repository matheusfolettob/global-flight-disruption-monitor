"""The four jobs end to end on SQLite with recorded responses (no real API).

Story: VY2001 Madrid -> Barcelona. The 10:00 snapshot sees it near Lleida on its way. By the
10:15 snapshot it has turned back west (receding: a clue), so it joins the watch. Every 2
minutes the watch sees it heading for Zaragoza: the engine opens a possible diversion, FR24
confirms it (actual destination Zaragoza) and Wingbits sends its path. It lands at Zaragoza.
Next day the closure finds the same aircraft leaving from Zaragoza, not Barcelona: chain
broken, FR24 checked, diverted, detected before landing. Two other flights close for free:
one by the chain, one because Wingbits saw it arrive.
"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app import worker
from app.config import Settings, get_settings
from app.detection.geo import bearing_deg, destination
from app.pipeline import closure
from app.pipeline.context import Context
from app.sources.factory import build_sources
from app.sources.fr24 import summary_from
from app.storage import db, repo
from app.storage.tables import (
    AirportRow,
    Base,
    ClosureFlightRow,
    EventRow,
    FlightRow,
    RunRow,
    WatchRow,
)
from tests.test_detection import AIRPORTS

T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
ZAZ = AIRPORTS["LEZG"]


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def fr24_row(fr24_id, flight, reg, hexid, orig, dest, first_seen, takeoff=None, actual=None,
             landed=None):  # fmt: skip
    return {"fr24_id": fr24_id, "flight": flight, "callsign": "VLG" + flight[2:],
            "operating_as": "VLG", "type": "A320", "reg": reg, "hex": hexid,
            "orig_icao": orig, "dest_icao": dest, "dest_icao_actual": actual,
            "datetime_takeoff": iso(takeoff) if takeoff else None,
            "datetime_landed": iso(landed) if landed else None,
            "first_seen": iso(first_seen), "last_seen": iso(first_seen),
            "flight_ended": landed is not None}  # fmt: skip


def wb_row(hexid, callsign, lat, lon, at, on_ground=False, heading=90, alt=30000):
    return {"h": hexid, "f": callsign, "la": lat, "lo": lon, "ra": iso(at), "og": on_ground,
            "ab": 0 if on_ground else alt, "gs": 0 if on_ground else 420, "th": heading,
            "sq": "1000"}  # fmt: skip


class World:
    """Answers FR24 and Wingbits from what the test puts in it."""

    def __init__(self):
        self.listing: list[dict] = []  # what FR24 lists for operating_as=VLG
        self.hidden: list[dict] = []  # flights FR24 knows but leaves out of operating_as
        self.fail_windows: set[str] = set()  # flight_datetime_from values that answer 500
        self.by_id: dict[str, dict] = {}  # what FR24 says about a flight looked up by id
        self.aircraft: list[dict] = []  # what Wingbits sees now (any area)
        self.calls: list[str] = []
        self.path_at = T0 - timedelta(minutes=20)  # the one point of the Wingbits path

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, dict(request.url.params)
        self.calls.append(f"{request.method} {path}")
        if path == "/api/flight-summary/light" and "flight_datetime_from" in params:
            a, b = params["flight_datetime_from"], params["flight_datetime_to"]
            if b <= a:  # what FR24 answered on 2026-12-01
                return httpx.Response(400, json={"message": "Validation failed"})
            if a in self.fail_windows:
                return httpx.Response(500, json={"message": "oops"})
            if "callsigns" in params:
                wanted = params["callsigns"].split(",")
                rows = [r for r in self.listing + self.hidden if r["callsign"] in wanted]
            else:
                rows = self.listing
            rows = [r for r in rows if a <= r["first_seen"][:19] < b]
            return httpx.Response(200, json={"data": rows})
        if path == "/api/flight-summary/light":
            ids = params["flight_ids"].split(",")
            self.calls.append("fr24 by id")
            return httpx.Response(200, json={"data": [self.by_id[i] for i in ids
                                                      if i in self.by_id]})  # fmt: skip
        if path == "/v1/flights" and request.method == "POST":
            areas = json.loads(request.content)
            return httpx.Response(200, json=[{"alias": a["alias"], "data": self.aircraft}
                                             for a in areas])  # fmt: skip
        if path == "/v1/flights/3443d1":
            return httpx.Response(200, json={"flight": {**self.aircraft[0], "nh": 250,
                                                        "nam": 20000}})  # fmt: skip
        if path == "/v1/flights/3443d1/path":
            return httpx.Response(200, json={"flight": {"path": [
                {"latitude": 40.9, "longitude": -2.0, "altitude": 30000,
                 "timestamp": int(self.path_at.timestamp())}]}})  # fmt: skip
        return httpx.Response(404, json={"error": path})


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'p.db'}")
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    Base.metadata.create_all(db.get_engine())
    with db.session_scope() as s:
        for a in AIRPORTS.values():
            s.add(AirportRow(icao=a.icao, iata=a.iata, name=a.name, kind="large_airport",
                             country="ES", latitude=a.latitude, longitude=a.longitude))  # fmt: skip
        s.add(AirportRow(icao="LEPA", iata="PMI", name="Palma", kind="large_airport",
                         country="ES", latitude=39.552, longitude=2.739))  # fmt: skip
    w = World()
    settings = Settings(_env_file=None, run_mode="live", fr24_api_token="f",
                        wingbits_api_key="w")  # fmt: skip
    w.ctx = Context(settings, build_sources(settings, transport=httpx.MockTransport(w.handler)))
    for client in (w.ctx.sources.fr24, w.ctx.sources.wingbits):  # no waiting in tests
        client._http.limiter.per_minute = None
    yield w
    get_settings.cache_clear()
    db.get_engine.cache_clear()


def job(name):
    return next(j for j in worker.jobs(get_settings()) if j.name == name)


def run(w: World, name: str, now: datetime):
    return worker.execute(w.ctx, job(name), now)


def flying(start, target, minutes):
    brg = bearing_deg(*start, target.latitude, target.longitude)
    return destination(*start, brg, 420 * minutes / 60)


def test_a_diversion_from_list_to_closure(world):
    w = world
    sent = []
    w.ctx.mailer = sent.append
    w.listing = [
        fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL", T0 - timedelta(minutes=50),
                 takeoff=T0 - timedelta(minutes=35)),
        fr24_row("z2", "VY3001", "EC-AAA", "aaaaaa", "LEBL", "LEPA", T0 - timedelta(minutes=40),
                 takeoff=T0 - timedelta(minutes=25)),
    ]  # fmt: skip

    # 10:00 listing: both flights, each charged once (1 credit while flying).
    stats = run(w, "listing", T0)
    assert stats["listed"] == 2 and stats["new"] == 2

    # 10:00 snapshot: VY2001 near Lleida heading to Barcelona; VY3001 at Palma, on the ground.
    lleida = (41.62, 0.60)
    w.aircraft = [wb_row("3443d1", "VLG2001", *lleida, T0, heading=90),
                  wb_row("aaaaaa", "VLG3001", 39.551, 2.738, T0, on_ground=True),
                  wb_row("bbbbbb", "VLG9999", 40.0, 0.0, T0)]  # fmt: skip
    stats = run(w, "snapshot", T0)
    assert stats["seen"] == 2 and stats["unlisted"] == ["VLG9999"] and stats["requests"] == 1
    assert stats["watches_opened"] == 0 and stats["arrived"] == 1

    # 10:15 snapshot: it turned back west a few minutes ago -> clue -> watch.
    turned = flying(lleida, ZAZ, 3)
    w.aircraft = [wb_row("3443d1", "VLG2001", *turned, T0 + timedelta(minutes=15), heading=250)]
    stats = run(w, "snapshot", T0 + timedelta(minutes=15))
    assert stats["watches_opened"] == 1 and stats["clues"]["receding"] == 1

    # Watch every 2 minutes on the way to Zaragoza; FR24 knows the new destination.
    w.by_id["z1"] = fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL",
                             T0 - timedelta(minutes=50), takeoff=T0 - timedelta(minutes=35),
                             actual="LEZG")  # fmt: skip
    pos = turned
    for minute in (17, 19, 21, 23):
        pos = flying(pos, ZAZ, 1)  # slowing down: 7 nm every 2 minutes
        w.aircraft = [wb_row("3443d1", "VLG2001", *pos, T0 + timedelta(minutes=minute),
                             heading=250)]  # fmt: skip
        run(w, "watch", T0 + timedelta(minutes=minute))
    with db.session_scope() as s:
        event = s.scalar(select(EventRow))
        assert event.state == "confirmed" and event.airport_icao == "LEZG"
        assert event.basis == "provider"
        assert {e["kind"] for e in event.evidence} >= {"receding", "provider_diverted"}
        watch_runs = s.scalars(select(RunRow).where(RunRow.job == "watch")).all()
        assert sum(r.spent.get("fr24", 0) for r in watch_runs) == 1  # one confirmation
    assert "GET /v1/flights/3443d1/path" in w.calls and "GET /v1/flights/3443d1" in w.calls
    # Confirmed in the same watch that opened it: one e-mail, the confirmed one (B29).
    assert [m.kind for m in sent] == ["confirmed"]
    assert "VY2001 MAD→BCN to ZAZ" in sent[0].subject
    assert "https://www.flightradar24.com/data/flights/vy2001#z1" in sent[0].html

    # It lands at Zaragoza; the watch sees it on the ground there.
    landed_at = T0 + timedelta(minutes=38)
    w.aircraft = [wb_row("3443d1", "VLG2001", ZAZ.latitude, ZAZ.longitude, landed_at,
                         on_ground=True)]  # fmt: skip
    run(w, "watch", T0 + timedelta(minutes=40))
    with db.session_scope() as s:
        f = s.scalar(select(FlightRow).where(FlightRow.fr24_id == "z1"))
        assert f.arrived_icao == "LEZG"
    assert len(sent) == 1  # the landing sends nothing

    # Next morning: the aircraft leaves Zaragoza (chain broken); VY3001's aircraft leaves
    # Palma (chain linked). The closure asks FR24 only about VY2001.
    w.listing += [
        fr24_row("z3", "VY2002", "EC-MLD", "3443D1", "LEZG", "LEBL", T0 + timedelta(hours=2)),
        fr24_row("z4", "VY3002", "EC-AAA", "aaaaaa", "LEPA", "LEBL", T0 + timedelta(hours=1)),
    ]  # fmt: skip
    with db.session_scope() as s:
        repo.upsert_summaries(s, [summary_from(r) for r in w.listing[2:]], "VLG", T0)
    w.by_id["z1"] = fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL",
                             T0 - timedelta(minutes=50), takeoff=T0 - timedelta(minutes=35),
                             actual="LEZG", landed=landed_at)  # fmt: skip
    w.calls.clear()
    with db.session_scope() as s:
        w.ctx.airports = repo.airports(s)
        day = closure.close_day(w.ctx, s, T0.date(), "VLG", 400, T0 + timedelta(days=1), {})
        assert day.flights == 4 and day.diverted == 1 and day.detected == 1
        assert day.settled_free == 1 and day.checked == 3  # z1 broken; z3, z4 no next flight yet
        assert day.unsettled == 2  # z3, z4: FR24 has nothing on them in this story
        rows = {r.flight_id: r for r in s.scalars(select(ClosureFlightRow))}
        by_fr24 = {f.fr24_id: rows[f.id] for f in s.scalars(select(FlightRow))}
        assert by_fr24["z1"].chain == "broken" and by_fr24["z1"].settled_by == "fr24"
        assert by_fr24["z1"].outcome == "detected" and by_fr24["z1"].lead_minutes > 10
        assert by_fr24["z1"].airport_right is True
        assert by_fr24["z2"].settled_by == "arrival" and by_fr24["z2"].outcome == "ok"
        assert by_fr24["z1"].snapshots == 2 and by_fr24["z1"].seen == 2
    assert w.calls == ["GET /api/flight-summary/light", "fr24 by id"]  # three in one request


def test_listing_window_moves_on_and_never_overlaps(world):
    w = world
    w.listing = [fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL",
                          T0 - timedelta(minutes=25))]  # fmt: skip
    first = run(w, "listing", T0)
    assert first["since"] == (T0 - timedelta(hours=3, minutes=10)).isoformat()
    assert first["until"] == (T0 - timedelta(minutes=10)).isoformat()
    second = run(w, "listing", T0 + timedelta(minutes=30))
    assert second["since"] == first["until"] and second["listed"] == 0
    with db.session_scope() as s:
        assert repo.last_run(s, "listing").spent == {"fr24": 2}  # two empty quarter-hours


def test_nothing_to_watch_leaves_no_run(world):
    assert run(world, "watch", T0) is None
    with db.session_scope() as s:
        assert s.scalar(select(RunRow)) is None and s.scalar(select(WatchRow)) is None


def test_a_failing_source_is_stored_not_raised(world):
    world.ctx.sources.wingbits = None
    stats = run(world, "snapshot", T0)
    assert stats == {}
    with db.session_scope() as s:
        r = repo.last_run(s, "snapshot")
        assert not r.ok and "wingbits" in r.errors


def test_closure_waits_for_the_morning_and_a_fully_watched_day(world):
    w = world
    run(w, "listing", T0)  # the worker started at 10:00 on the 29th
    with db.session_scope() as s:
        assert closure.due_day(s, w.ctx, T0 + timedelta(days=1)) is None  # 29th: partly watched
        assert closure.due_day(s, w.ctx, T0 + timedelta(days=2, hours=-1)) is None  # 09:00
        assert closure.due_day(s, w.ctx, T0 + timedelta(days=2)) == (T0 + timedelta(days=1)).date()
        # stopped on the 1st: on the 2nd the 30th (oldest pending) comes first
        assert closure.due_day(s, w.ctx, T0 + timedelta(days=3)) == (T0 + timedelta(days=1)).date()


def test_listing_never_sends_an_empty_window(world):
    """2026-12-01: a listing 30 min + a few ms after the last left a sub-second window and
    FR24 answered 400; the whole listing failed and asked again for what it had paid."""
    w = world
    run(w, "listing", T0 + timedelta(seconds=36, microseconds=12000))
    stats = run(w, "listing", T0 + timedelta(minutes=30, seconds=36, microseconds=512000))
    with db.session_scope() as s:
        assert repo.last_run(s, "listing").ok
    assert stats["until"] == (T0 + timedelta(minutes=20)).isoformat()  # whole minutes


def test_a_failed_window_keeps_the_progress_before_it(world):
    w = world
    w.listing = [fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL",
                          T0 - timedelta(minutes=55))]  # fmt: skip
    run(w, "listing", T0 - timedelta(hours=3))  # the list is complete up to 06:50
    w.fail_windows = {"2026-11-29T09:20:00"}
    stats = run(w, "listing", T0 + timedelta(minutes=30))  # windows from 06:50 to 10:20
    assert stats["until"] == "2026-11-29T09:20:00+00:00" and stats["listed"] == 1
    w.fail_windows = set()
    w.calls.clear()
    stats = run(w, "listing", T0 + timedelta(minutes=60))
    assert stats["since"] == "2026-11-29T09:20:00+00:00"  # starts at the failed window
    assert len(w.calls) == 6  # 09:20 to 10:50 in quarter-hours, nothing asked twice


def test_a_flight_first_seen_long_before_takeoff_is_still_looked_for(world):
    w = world
    w.listing = [
        fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL", T0 - timedelta(hours=2))
    ]  # transponder on at the gate 2 h ago
    run(w, "listing", T0)
    w.aircraft = [wb_row("3443d1", "VLG2001", 40.9, -2.0, T0, heading=60)]
    stats = run(w, "snapshot", T0)
    assert stats["looking_for"] == 1 and stats["seen"] == 1
    with db.session_scope() as s:
        f = s.scalar(select(FlightRow))
        assert repo.utc(f.departed_at) == T0  # Wingbits saw the takeoff FR24 did not give


def test_an_aircraft_missing_from_the_list_is_looked_up_once(world):
    w = world
    w.listing = [
        fr24_row(
            "z1",
            "VY2001",
            "EC-MLD",
            "3443D1",
            "LEMD",
            "LEBL",
            T0 - timedelta(minutes=50),
            takeoff=T0 - timedelta(minutes=35),
        )
    ]
    w.hidden = [
        fr24_row(
            "h1",
            "VY7001",
            "EC-HID",
            "4CA123",
            "LEBL",
            "EHAM",
            T0 - timedelta(minutes=40),
            takeoff=T0 - timedelta(minutes=30),
        )
    ]
    run(w, "listing", T0)
    w.aircraft = [wb_row("3443d1", "VLG2001", 41.0, -1.5, T0),
                  wb_row("4ca123", "VLG7001", 42.5, 2.5, T0, heading=10)]  # fmt: skip
    first = run(w, "snapshot", T0)
    assert first["unlisted"] == ["VLG7001"] and "unlisted_looked_up" not in first
    run(w, "listing", T0 + timedelta(minutes=30))  # covers the moment it was first seen
    w.aircraft = [wb_row("3443d1", "VLG2001", 41.2, 0.0, T0 + timedelta(minutes=15)),
                  wb_row("4ca123", "VLG7001", 44.0, 3.0, T0 + timedelta(minutes=15),
                         heading=10)]  # fmt: skip
    second = run(w, "snapshot", T0 + timedelta(minutes=15))
    assert second["unlisted_looked_up"] == 1 and second["unlisted_added"] == 1
    assert second["unlisted"] == [] and second["seen"] == 2
    third = run(w, "snapshot", T0 + timedelta(minutes=30))
    assert "unlisted_looked_up" not in third  # in the list now: never asked again


def test_the_next_flight_of_the_same_aircraft_is_not_drawn_on_the_earlier_one(world):
    """2026-12-01: EC-MEL near Barcelona at 23:12 was drawn on its earlier VY8534 BCN-ALG
    (same hex, other callsign). It must count as unlisted, never as VY8534."""
    w = world
    w.listing = [
        fr24_row("z1", "VY8534", "EC-MEL", "3443D1", "LEBL", "LEPA",  # earlier flight
                 T0 - timedelta(hours=3), takeoff=T0 - timedelta(hours=3)),
        fr24_row("z2", "VY2001", "EC-MLD", "aaaaaa", "LEMD", "LEBL",  # keeps BCN in the snapshot
                 T0 - timedelta(minutes=50), takeoff=T0 - timedelta(minutes=35)),
    ]  # fmt: skip
    run(w, "listing", T0)
    w.aircraft = [wb_row("3443d1", "VLG8535", 41.3, 2.3, T0, alt=2800)]  # next flight, unlisted
    stats = run(w, "snapshot", T0)
    assert stats["seen"] == 0 and stats["unlisted"] == ["VLG8535"]
    with db.session_scope() as s:
        f = s.scalar(select(FlightRow).where(FlightRow.fr24_id == "z1"))
        assert repo.last_position(s, f) is None and f.arrived_icao is None


def test_a_position_without_callsign_only_counts_inside_the_flight_time(world):
    from app.pipeline.snapshot import same_flight
    from app.sources.models import AircraftState

    w = world
    w.listing = [
        fr24_row(
            "z1",
            "VY2001",
            "EC-MLD",
            "3443D1",
            "LEMD",
            "LEBL",
            T0 - timedelta(minutes=50),
            takeoff=T0 - timedelta(minutes=35),
        )
    ]
    run(w, "listing", T0)
    with db.session_scope() as s:
        f = s.scalar(select(FlightRow))
        aps = repo.airports(s)

        def at(minutes):
            return AircraftState("wingbits", "3443d1", None, 41.0, 0.0,
                                 T0 + timedelta(minutes=minutes), False)  # fmt: skip

        assert same_flight(f, at(0), aps)  # in the air, as expected
        assert not same_flight(f, at(180), aps)  # hours after its landing: another flight


# --- landing check (B26) -----------------------------------------------------------------


def landed_world(w, actual="LEBL", landed=True):
    """VY2001 MAD-BCN took off at T0-35 min; Wingbits saw it once mid-route, never arriving."""
    takeoff, first = T0 - timedelta(minutes=35), T0 - timedelta(minutes=50)
    w.listing = [fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL", first,
                          takeoff=takeoff)]  # fmt: skip
    run(w, "listing", T0)
    w.aircraft = [wb_row("3443d1", "VLG2001", 41.0, -1.5, T0, heading=60)]
    run(w, "snapshot", T0)
    w.aircraft = []
    w.by_id["z1"] = fr24_row("z1", "VY2001", "EC-MLD", "3443D1", "LEMD", "LEBL", first,
                             takeoff=takeoff, actual=actual,
                             landed=T0 + timedelta(minutes=30) if landed else None)  # fmt: skip


def by_id_calls(w):
    return w.calls.count("fr24 by id")


def test_a_flight_nobody_saw_arrive_is_asked_once_after_its_expected_landing(world):
    w = world
    landed_world(w)
    early = run(w, "snapshot", T0 + timedelta(minutes=30))  # expected landing ~T0+21
    assert "landing_check" not in early and by_id_calls(w) == 0
    stats = run(w, "snapshot", T0 + timedelta(minutes=90))
    assert stats["landing_check"]["asked"] == 1
    assert stats["landing_check"]["landed_planned"] == 1
    with db.session_scope() as s:
        f = s.scalar(select(FlightRow))
        assert f.landed_at is not None and f.actual_destination_icao == "LEBL"
        assert s.scalar(select(EventRow)) is None
    again = run(w, "snapshot", T0 + timedelta(minutes=180))
    assert "landing_check" not in again and by_id_calls(w) == 1  # known now: never again


def test_a_landing_elsewhere_out_of_coverage_becomes_a_diversion(world):
    w = world
    landed_world(w, actual="LEZG")
    stats = run(w, "snapshot", T0 + timedelta(minutes=90))
    assert stats["landing_check"]["landed_elsewhere"] == 1
    with db.session_scope() as s:
        e = s.scalar(select(EventRow))
        assert e.airport_icao == "LEZG" and e.basis == "provider"
        assert e.state == "closed" and e.closure == "post_landing_window_elapsed"


def test_a_flight_still_flying_is_asked_again_three_times_at_most(world):
    w = world
    landed_world(w, landed=False, actual=None)
    asked = []
    for minutes in (90, 105, 135, 180, 225, 270):
        stats = run(w, "snapshot", T0 + timedelta(minutes=minutes))
        asked.append(stats.get("landing_check", {}).get("still_flying", 0))
    assert asked == [1, 0, 1, 1, 0, 0]  # 45 min apart, 3 times, then left to the closure


def test_unclear_mode_trusts_a_flight_last_seen_low_near_its_destination(world):
    w = world
    w.ctx.settings.fr24_landing_check = "unclear"
    landed_world(w)
    w.aircraft = [wb_row("3443d1", "VLG2001", 41.35, 1.8, T0 + timedelta(minutes=15),
                         alt=4000)]  # 13 nm from Barcelona, descending  # fmt: skip
    run(w, "snapshot", T0 + timedelta(minutes=15))
    w.aircraft = []
    stats = run(w, "snapshot", T0 + timedelta(minutes=90))
    assert stats["landing_check"] == {"guessed_free": 1} and by_id_calls(w) == 0


def test_all_mode_measures_the_free_guess(world):
    w = world
    landed_world(w)
    w.aircraft = [wb_row("3443d1", "VLG2001", 41.35, 1.8, T0 + timedelta(minutes=15),
                         alt=4000)]  # fmt: skip
    run(w, "snapshot", T0 + timedelta(minutes=15))
    w.aircraft = []
    stats = run(w, "snapshot", T0 + timedelta(minutes=90))
    assert stats["landing_check"]["guess_landed"] == 1
    assert stats["landing_check"]["guess_right"] == 1


def test_a_holding_alert_on_a_normal_flight_is_not_a_false_alarm():
    from types import SimpleNamespace

    assert closure.judge("normal", SimpleNamespace(kind="holding"), None) == ("ok", None)
    assert closure.judge("normal", SimpleNamespace(kind="diversion"), None)[0] == "false_alarm"
