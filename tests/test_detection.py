"""Detection on hand-built tracks: positions every 2 minutes, as the cycle collects them."""

from datetime import UTC, datetime, timedelta

from app.detection.engine import ProviderNews, evaluate, expire
from app.detection.geo import bearing_deg, destination, distance_nm
from app.detection.models import Basis, Closure, Kind, State
from app.sources.models import AircraftState, Airport, Route

T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
AIRPORTS = {
    "LEBL": Airport("LEBL", "BCN", "Barcelona", 41.297, 2.078),
    "LEMD": Airport("LEMD", "MAD", "Madrid", 40.472, -3.561),
    "LEZG": Airport("LEZG", "ZAZ", "Zaragoza", 41.666, -1.041),
    "LEVC": Airport("LEVC", "VLC", "Valencia", 39.489, -0.481),
    "LERS": Airport("LERS", "REU", "Reus", 41.147, 1.167),
    "LEGE": Airport("LEGE", "GRO", "Girona", 41.901, 2.760),
}
BCN_MAD = Route("VLG1234", AIRPORTS["LEBL"], AIRPORTS["LEMD"], flight_number="VY1234")
MAD_BCN = Route("VLG2001", AIRPORTS["LEMD"], AIRPORTS["LEBL"], flight_number="VY2001")


def at(lat, lon, minute, on_ground=False, squawk="1000", alt=30000):
    return AircraftState("wingbits", "3443d1", "VLG1234", lat, lon, T0 + timedelta(minutes=minute),
                         on_ground, 0 if on_ground else alt, 0 if on_ground else 420, 0,
                         squawk=squawk)  # fmt: skip


def fly(start, target, minutes, t0=0, step=2, speed_kt=420, squawk="1000"):
    """Points every ``step`` minutes flying straight at ``target`` (lat, lon)."""
    lat, lon = start
    out = []
    for m in range(0, minutes + 1, step):
        out.append(at(lat, lon, t0 + m, squawk=squawk))
        brg = bearing_deg(lat, lon, *target)
        remaining = distance_nm(lat, lon, *target)
        lat, lon = destination(lat, lon, brg, min(speed_kt * step / 60, remaining))
    return out


def run(route, track, news=None, current=None, minute=None):
    """Evaluate as the cycle would: once per new position."""
    event, log = current, []
    for i in range(1, len(track) + 1):
        now = track[i - 1].observed_at if minute is None else T0 + timedelta(minutes=minute)
        d = evaluate(route, track[:i], AIRPORTS, event, now, news)
        event = d.event
        log.append(d)
    return event, log


LLEIDA = (41.62, 0.60)
MID_BCN_MAD = (41.0, -1.5)
ZAZ = (41.666, -1.041)
MAD = (40.472, -3.561)
BCN = (41.297, 2.078)


def test_normal_route_raises_nothing():
    event, log = run(BCN_MAD, fly(LLEIDA, MAD, 32))
    assert event is None and not any(d.ask_providers for d in log)


def holding_over(airport, minutes):
    """Standard hold: about 4 minutes per circuit, 15 nm out, sampled every 2 minutes with a
    30-second offset; positions swing back and forth instead of moving away."""
    center = destination(*airport, 45, 15)
    track = []
    for i in range(minutes // 2):
        minute = i * 2 + 0.5
        phase = (minute % 4) / 4 * 360
        track.append(at(*destination(*center, phase, 3), minute, alt=9000))
    return track


def test_circling_near_the_destination_is_a_possible_alert_without_an_airport():
    """2026-12-02 VY1200 circled over Logrono, then went to Bilbao: flag it while it circles."""
    track = holding_over(MAD, 32)
    event, log = run(BCN_MAD, track)
    first = next(i for i, d in enumerate(log) if d.event is not None)
    assert first <= 6  # within ~12 minutes of circling
    assert event.state == State.POSSIBLE and event.kind == Kind.HOLDING
    assert event.airport_icao is None and event.band == "low"
    assert event.evidence[0].kind == "holding" and log[-1].ask_providers  # FR24 every 10 min
    # FR24 then reports another airport: confirmed diversion, the holding stays in the evidence.
    news = ProviderNews(diverted_to="LEVC", diverted_source="fr24")
    d = evaluate(BCN_MAD, track, AIRPORTS, event, track[-1].observed_at, news)
    assert d.event.state == State.CONFIRMED and d.event.kind == Kind.DIVERSION
    assert d.event.airport_icao == "LEVC" and d.event.opened_at == event.opened_at


def test_a_hold_that_ends_at_the_destination_is_dismissed():
    track = holding_over(MAD, 32)
    event, _ = run(BCN_MAD, track)
    landed = at(*MAD, 40, on_ground=True)
    d = evaluate(BCN_MAD, [*track, landed], AIRPORTS, event, landed.observed_at)
    assert d.event.state == State.CLOSED and d.event.closure == Closure.DISMISSED


def test_a_go_around_is_a_possible_alert():
    track = fly(LLEIDA, MAD, 26)[:-1]
    final = [at(*destination(*MAD, 60, 4), 27, alt=1800),
             at(*destination(*MAD, 240, 3), 29, alt=3600)]  # fmt: skip
    event, _ = run(BCN_MAD, track + final)
    assert event.kind == Kind.HOLDING and event.evidence[0].kind == "go_around"
    assert event.confidence == 0.5


def test_turn_back_to_an_alternate_is_possible_then_landed_on_the_ground():
    # MAD -> BCN, past Zaragoza near Lleida, turns back west to Zaragoza.
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    event, log = run(MAD_BCN, track)
    assert event.state == State.POSSIBLE and event.airport_icao == "LEZG"
    assert event.basis == Basis.INFERRED and event.kind == Kind.DIVERSION
    assert 0.5 <= event.confidence <= 0.85 and log[-1].ask_providers
    ground = at(41.667, -1.04, 30, on_ground=True)
    d = evaluate(MAD_BCN, [*track, ground], AIRPORTS, event, ground.observed_at)
    # Seen on the ground at the alert's airport: it landed there (time = that sighting).
    assert d.event.state == State.LANDED and d.event.basis == Basis.OBSERVED
    assert d.event.landed_icao == "LEZG" and d.event.landed_at == ground.observed_at
    assert not d.ask_providers


def test_return_to_origin():
    # BCN -> MAD, 60 nm out, turns back to Barcelona.
    out = fly(BCN, MAD, 14)
    back = fly((out[-1].latitude, out[-1].longitude), BCN, 14, t0=16)
    event, _ = run(BCN_MAD, out + back)
    assert event is not None and event.kind == Kind.RETURN_TO_ORIGIN
    assert event.airport_icao == "LEBL"


def test_departure_climb_out_is_not_a_diversion():
    # Leaving BCN north-east (away from MAD) for the first minutes.
    track = fly(BCN, (41.6, 2.6), 6)
    event, _ = run(BCN_MAD, track)
    assert event is None


def test_waiting_at_the_gate_is_not_a_return():
    gate = [at(41.297, 2.078, m, on_ground=True) for m in (0, 2, 4)]
    event, _ = run(BCN_MAD, gate)
    assert event is None


def test_provider_confirms_then_lands_then_closes():
    track = fly(MID_BCN_MAD, MAD, 6)
    news = ProviderNews(diverted_to="LEVC", diverted_source="fr24")
    d = evaluate(BCN_MAD, track, AIRPORTS, None, T0 + timedelta(minutes=6), news)
    assert d.event.state == State.CONFIRMED and d.event.basis == Basis.PROVIDER
    # Confirmed, but the landing is still unknown: keep asking (2026-12-02, VY1200).
    assert d.event.airport_icao == "LEVC" and d.ask_providers
    landed = ProviderNews("LEVC", "fr24", "LEVC", T0 + timedelta(minutes=40))
    d = evaluate(BCN_MAD, track, AIRPORTS, d.event, T0 + timedelta(minutes=45), landed)
    assert d.event.state == State.LANDED and d.event.landed_icao == "LEVC"
    assert not d.ask_providers
    d = evaluate(BCN_MAD, track, AIRPORTS, d.event, T0 + timedelta(minutes=71), landed)
    assert d.event.state == State.CLOSED and d.event.closure == Closure.POST_LANDING
    assert d.event.closed_at == T0 + timedelta(minutes=70)


def test_estimate_never_replaces_provider_airport():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    news = ProviderNews(diverted_to="LERS", diverted_source="aeroapi")
    event, _ = run(MAD_BCN, track, news)
    assert event.airport_icao == "LERS" and event.basis == Basis.PROVIDER


def test_a_turn_that_ends_at_the_planned_destination_is_dismissed():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    event, _ = run(MAD_BCN, track)
    assert event.state == State.POSSIBLE
    at_bcn = at(41.297, 2.078, 120, on_ground=True)
    d = evaluate(MAD_BCN, [*track, at_bcn], AIRPORTS, event, at_bcn.observed_at)
    assert d.event.state == State.CLOSED and d.event.closure == Closure.DISMISSED


def test_a_landing_elsewhere_counts_even_if_the_flight_goes_on_later():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    event, _ = run(MAD_BCN, track)
    ground = at(41.667, -1.04, 30, on_ground=True)
    event = evaluate(MAD_BCN, [*track, ground], AIRPORTS, event, ground.observed_at).event
    assert event.state == State.LANDED
    at_bcn = at(41.297, 2.078, 120, on_ground=True)
    d = evaluate(MAD_BCN, [*track, ground, at_bcn], AIRPORTS, event, at_bcn.observed_at)
    assert d.event.state == State.CLOSED and d.event.closure == Closure.POST_LANDING
    assert d.event.landed_icao == "LEZG"


def test_emergency_squawk_asks_providers_and_raises_confidence():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12, squawk="7700")
    event, log = run(MAD_BCN, track)
    assert any(e.kind == "emergency_squawk" for e in event.evidence)
    assert log[0].ask_providers is False and log[-1].ask_providers
    calm, _ = run(MAD_BCN, fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12))
    assert event.confidence > calm.confidence


def test_idempotent_and_states_never_go_back():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    event, _ = run(MAD_BCN, track)
    now = track[-1].observed_at
    again = evaluate(MAD_BCN, track, AIRPORTS, event, now)
    assert again.event == event and not again.changed
    news = ProviderNews(diverted_to="LEZG", diverted_source="fr24")
    confirmed = evaluate(MAD_BCN, track, AIRPORTS, event, now, news).event
    later = evaluate(MAD_BCN, track, AIRPORTS, confirmed, now).event
    assert later.state == State.CONFIRMED and later.basis == Basis.PROVIDER
    assert len({e.key for e in later.evidence}) == len(later.evidence)


def test_expire_after_three_hours_without_data():
    track = fly((41.45, -0.2), BCN, 10) + fly(LLEIDA, ZAZ, 10, t0=12)
    event, _ = run(MAD_BCN, track)
    assert expire(event, event.last_data_at + timedelta(minutes=179)).state == State.POSSIBLE
    closed = expire(event, event.last_data_at + timedelta(minutes=180))
    assert closed.state == State.CLOSED and closed.closure == Closure.STALE


def test_provider_news_from_confirmation_result():
    from app.pipeline.confirm import ConfirmationResult, Signal, Suspect

    r = ConfirmationResult(Suspect("VLG1", "3a1b2c"))
    r.signals = [Signal("wingbits", "emergency", None, T0, "general"),
                 Signal("fr24", "diverted_to", "LEVC", T0),
                 Signal("fr24", "landed", "LEVC", T0 + timedelta(minutes=5))]  # fmt: skip
    n = ProviderNews.from_confirmation(r)
    assert (n.diverted_to, n.diverted_source, n.landed_icao) == ("LEVC", "fr24", "LEVC")
    assert ProviderNews.from_confirmation(None) == ProviderNews()


def test_confirmed_by_a_provider_then_seen_on_the_ground_there_is_landed():
    """2026-12-02 VY1200 BCN-RJL: FR24 reported BIO at 07:26, Wingbits saw it on the ground at
    BIO at 07:39, and the alert stayed Confirmed with "no new data" for hours."""
    track = fly(MID_BCN_MAD, MAD, 6)
    news = ProviderNews(diverted_to="LEVC", diverted_source="fr24")
    event = evaluate(BCN_MAD, track, AIRPORTS, None, T0 + timedelta(minutes=6), news).event
    assert event.state == State.CONFIRMED
    ground = at(39.489, -0.481, 40, on_ground=True)
    d = evaluate(BCN_MAD, [*track, ground], AIRPORTS, event, ground.observed_at)
    assert d.event.state == State.LANDED and d.event.landed_at == ground.observed_at
    assert d.event.basis == Basis.PROVIDER  # the airport still comes from FR24
    later = T0 + timedelta(minutes=71)
    d = evaluate(BCN_MAD, [*track, ground], AIRPORTS, d.event, later)
    assert d.event.state == State.CLOSED and d.event.closure == Closure.POST_LANDING
