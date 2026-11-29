import gzip
from datetime import UTC, datetime

import httpx

from app.sources import routebook
from app.sources.models import Airport
from app.sources.routebook import RouteBook, parse

FILE = """Callsign,Code,Number,AirlineCode,AirportCodes
VLG48QJ,VLG,48QJ,VLG,LIMC-LEBL
VLG3JC,VLG,3JC,VLG,LEBL-LEST
VLG77AB,VLG,77AB,VLG,LEBL-LEPA-LEMH
RYR1,RYR,1,RYR,EIDW-EGSS
VLG9,VLG,9,VLG,unknown
"""
AIRPORTS = {
    "LIMC": Airport("LIMC", "MXP", "Milan", 45.630, 8.723),
    "LEBL": Airport("LEBL", "BCN", "Barcelona", 41.297, 2.078),
    "LEST": Airport("LEST", "SCQ", "Santiago", 42.896, -8.415),
    "LEPA": Airport("LEPA", "PMI", "Palma", 39.552, 2.739),
    "LEMH": Airport("LEMH", "MAH", "Menorca", 39.863, 4.219),
}


def test_parse_keeps_only_monitored_airlines_and_real_routes():
    rows = parse(FILE, ["VLG"])
    assert set(rows) == {"VLG48QJ", "VLG3JC", "VLG77AB"}
    assert rows["VLG77AB"].airports == ("LEBL", "LEPA", "LEMH")
    assert set(parse(FILE)) >= {"RYR1"}


def test_lookup_and_plausible():
    book = RouteBook(parse(FILE, ["VLG"]), AIRPORTS)
    r = book.lookup("VLG48QJ", 41.29, 2.08)  # seen at Barcelona on the first run
    assert (r.origin.iata, r.destination.iata, r.plausible) == ("MXP", "BCN", True)
    assert r.flight_number == "VLG48QJ" and r.source == "routebook"
    far = book.lookup("VLG3JC", 52.0, 13.0)  # Berlin: nowhere near BCN-SCQ
    assert far.plausible is False
    assert book.lookup("VLG3JC").plausible is None
    assert book.lookup("VLG404") is None


def test_multi_stop_picks_the_leg_from_the_position():
    book = RouteBook(parse(FILE, ["VLG"]), AIRPORTS)
    first = book.lookup("VLG77AB", 40.5, 2.4)  # between BCN and PMI
    second = book.lookup("VLG77AB", 39.7, 3.5)  # between PMI and MAH
    assert (first.origin.icao, first.destination.icao) == ("LEBL", "LEPA")
    assert (second.origin.icao, second.destination.icao) == ("LEPA", "LEMH")
    assert [s.icao for s in first.stops] == ["LEPA"]


def test_routes_shape_matches_the_flow():
    book = RouteBook(parse(FILE, ["VLG"]), AIRPORTS)
    out = book.routes([("VLG48QJ", 41.29, 2.08), ("VLG404", 41, 2)])
    assert list(out) == ["VLG48QJ"]


def test_download_unzips(monkeypatch):
    data = gzip.compress(FILE.encode())
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(
        200, content=data, request=httpx.Request("GET", routebook.ROUTES_URL)))  # fmt: skip
    assert routebook.download().startswith("Callsign")


def test_routes_table_round_trip():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.storage import repo
    from app.storage import routes as routes_loader
    from app.storage.tables import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        now = datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
        assert routes_loader.load(s, FILE, ["VLG"], now) == 3
        assert routes_loader.load(s, FILE, ["VLG"], now) == 3  # reload replaces
        book = repo.route_book(s)
        assert len(book) == 3 and book.lookup("VLG3JC").destination.icao == "LEST"
        assert repo.routes_loaded_at(s) == now
