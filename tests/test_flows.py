from datetime import UTC, datetime

from app.detection.engine import ProviderNews
from app.flows import confirmation, positions, routes
from app.sources.http import QuotaExceeded, Unavailable
from app.sources.models import AeroFlight, AircraftState, Airport, AutopilotState, Route
from tests.test_fr24 import DIVERTED, LIVE

T = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def state(cs, la=41.3, lo=2.1, t=T, src="opensky"):
    return AircraftState(src, "3443d1", cs, la, lo, t, False, 10000, 250, 270)


# --- positions ---


def test_positions_falls_back_to_backup():
    def down(_):
        raise Unavailable("opensky", "timed out")

    result = positions.collect(
        ["VLG"], [("opensky", down), ("wingbits", lambda a: [state("VLG1")])]
    )
    assert result.source == "wingbits" and "opensky" in result.errors
    assert list(result.by_callsign) == ["VLG1"]


def test_positions_all_down():
    def out(_):
        raise QuotaExceeded("opensky", "429")

    result = positions.collect(["VLG"], [("opensky", out)])
    assert result.source is None and result.states == []


def test_by_callsign_keeps_newest():
    old = state("VLG1", t=datetime(2026, 11, 29, 11, 0, tzinfo=UTC))
    new = state("VLG1", la=42)
    result = positions.PositionsResult("x", [new, old])
    assert result.by_callsign["VLG1"].latitude == 42


# --- routes ---


class FakeBook:
    def __init__(self, found=None, fail=False):
        self.found, self.fail, self.asked = found or {}, fail, []

    def routes(self, planes):
        self.asked = [p[0] for p in planes]
        if self.fail:
            raise Unavailable("routebook", "down")
        return self.found


class FakeFr24:
    def __init__(self, summaries=(), fail=False):
        self.summaries, self.fail, self.asked = list(summaries), fail, []

    def summaries_by_callsigns(self, callsigns):
        self.asked = callsigns
        if self.fail:
            raise QuotaExceeded("fr24", "cap")
        return self.summaries

    def latest_by_callsign(self, cs):
        if self.fail:
            raise QuotaExceeded("fr24", "cap")
        return self.summaries[0] if self.summaries else None

    def summaries_by_ids(self, ids):
        return self.summaries


def route(cs, plausible=True):
    return Route(cs, "routebook", Airport("LEBL"), Airport("LEMD"), plausible=plausible)


def test_routes_book_first_fr24_for_missing_and_implausible():
    from app.sources.fr24 import summary_from

    adsb = FakeBook({"VLG1": route("VLG1"), "VLG2": route("VLG2", plausible=False)})
    fr24 = FakeFr24([summary_from({**LIVE, "callsign": "VLG2"}),
                     summary_from({**LIVE, "callsign": "VLG3", "fr24_id": "z"})])  # fmt: skip
    states = {cs: state(cs) for cs in ("VLG1", "VLG2", "VLG3", "VLG4")}
    result = routes.identify(states, adsb, fr24, known={"VLG4": route("VLG4")})
    assert adsb.asked == ["VLG1", "VLG2", "VLG3"]  # VLG4 already known
    assert fr24.asked == ["VLG2", "VLG3"]
    assert result.routes["VLG1"].source == "routebook"
    assert result.routes["VLG2"].source == "fr24" and result.routes["VLG3"].fr24_id == "z"
    assert result.missing == []


def test_routes_survive_failures():
    adsb = FakeBook(fail=True)
    fr24 = FakeFr24(fail=True)
    result = routes.identify({"VLG1": state("VLG1")}, adsb, fr24)
    assert result.missing == ["VLG1"] and set(result.errors) == {"routebook", "fr24"}


def test_implausible_route_kept_when_fr24_has_nothing():
    adsb = FakeBook({"VLG2": route("VLG2", plausible=False)})
    result = routes.identify({"VLG2": state("VLG2")}, adsb, FakeFr24())
    assert result.routes["VLG2"].plausible is False


# --- confirmation ---


class FakeAero:
    def __init__(self, flight=None):
        self.flight, self.ident = flight, None

    def current_flight(self, ident):
        self.ident = ident
        return self.flight


class FakeWingbits:
    def flight(self, icao24):
        return None, AutopilotState(icao24, T, 6000, 145, -1500, "general")

    def path(self, icao24):
        return []


def test_confirmation_collects_every_signal():
    from app.sources.fr24 import summary_from

    aero = FakeAero(AeroFlight("x", "VLG1234", None, "VY1234", None, "LEBL", "LEZG",
                               True, False, "Diverted", T, None, None))  # fmt: skip
    suspect = confirmation.Suspect("VLG24CL", "LEMD")
    result = confirmation.confirm(suspect, FakeFr24([summary_from(DIVERTED)]), aero,
                                  FakeWingbits())  # fmt: skip
    kinds = {s.kind for s in result.signals}
    assert {"diverted_to", "landed", "diverted_flag", "emergency"} <= kinds
    assert result.provider_confirms and result.confirmed_airport == "LEZG"
    assert aero.ident == "VY1234"  # flight number taken from the FR24 summary


def test_confirmation_without_providers_or_with_failures():
    suspect = confirmation.Suspect("VLG24CL", "LEMD", icao24="3443d1")
    empty = confirmation.confirm(suspect)
    assert empty.signals == [] and not empty.provider_confirms
    failed = confirmation.confirm(suspect, fr24=FakeFr24(fail=True))
    assert "fr24" in failed.errors and failed.signals == []


def test_destination_changed_counts_only_on_a_checked_route_with_the_same_origin():
    aero = FakeAero(AeroFlight("x", "VLG1234", None, None, None, "LEBL", "LEZG",
                               False, False, "En Route", T, None, None))  # fmt: skip
    checked = confirmation.Suspect("VLG24CL", "LEMD", flight_number="VLG1234",
                                   origin_icao="LEBL", route_verified=True)  # fmt: skip
    result = confirmation.confirm(checked, aeroapi=aero)
    assert [s.kind for s in result.signals] == ["destination_changed"]
    assert not result.provider_confirms and aero.ident == "VLG1234"


def test_other_destination_on_an_unchecked_or_other_route_is_a_mismatch_not_a_diversion():
    # 2026-11-29, VLG48QJ: routes file said LIMC-LEBL; AeroAPI said LEVC-LIRQ, not diverted.
    aero = FakeAero(AeroFlight("x", "VLG48QJ", None, None, None, "LEVC", "LIRQ",
                               False, False, "En Route", T, None, None))  # fmt: skip
    for suspect in (
        confirmation.Suspect("VLG48QJ", "LEBL", origin_icao="LIMC", route_verified=False),
        confirmation.Suspect("VLG48QJ", "LEBL", origin_icao="LIMC", route_verified=True),
    ):
        result = confirmation.confirm(suspect, aeroapi=aero)
        assert [s.kind for s in result.signals] == ["route_mismatch"]
        assert ProviderNews.from_confirmation(result).diverted_to is None
