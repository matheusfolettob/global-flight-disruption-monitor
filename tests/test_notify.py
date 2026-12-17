"""Alert e-mails (B29): which change sends which e-mail, and what the e-mail says."""

from dataclasses import replace

from app import notify
from app.detection.models import Basis, Closure, Kind, State
from app.notify import build, fr24_link, kind_to_send, sample


def ev(kind="possible"):
    return sample(kind)[0]


def test_opening_sends_possible_or_holding():
    assert kind_to_send(None, ev("possible")) == "possible"
    assert kind_to_send(None, ev("holding")) == "holding"


def test_opened_and_confirmed_at_once_sends_only_confirmed():
    assert kind_to_send(None, ev("confirmed")) == "confirmed"


def test_possible_then_confirmed_sends_confirmed_once():
    possible, confirmed = ev("possible"), ev("confirmed")
    assert kind_to_send(possible, confirmed) == "confirmed"
    landed = replace(confirmed, state=State.LANDED, landed_icao="LEVC")
    assert kind_to_send(confirmed, landed) is None
    assert kind_to_send(landed, replace(landed, state=State.CLOSED)) is None


def test_holding_that_gets_an_airport_sends_possible():
    holding = ev("holding")
    estimated = replace(holding, kind=Kind.DIVERSION, airport_icao="LEVC", confidence=0.6)
    assert kind_to_send(holding, estimated) == "possible"


def test_new_estimate_dismissal_and_expiry_send_nothing():
    possible = ev("possible")
    assert kind_to_send(possible, replace(possible, airport_icao="LEZG")) is None
    dismissed = replace(possible, state=State.CLOSED, closure=Closure.DISMISSED)
    assert kind_to_send(possible, dismissed) is None
    assert kind_to_send(possible, replace(possible, state=State.CLOSED)) is None


def test_landing_seen_elsewhere_without_a_provider_is_confirmed():
    possible = ev("possible")
    landed = replace(
        possible, state=State.LANDED, basis=Basis.OBSERVED, confirmed_at=possible.opened_at
    )
    assert kind_to_send(possible, landed) == "confirmed"


def test_every_email_links_to_flightradar24():
    event, airports = sample("possible")
    for kind in ("possible", "holding", "confirmed"):
        event, airports = sample(kind)
        msg = build(
            kind,
            event,
            airports,
            fr24_id="3a8b2c1d",
            dashboard_url="https://x.sslip.io",
            event_id=7,
        )
        link = "https://www.flightradar24.com/data/flights/vy3000#3a8b2c1d"
        assert link in msg.text and link in msg.html
        assert "Open on Flightradar24" in msg.html
        assert "https://x.sslip.io/#alert-7" in msg.html


def test_subjects_say_what_happened():
    event, airports = sample("possible")
    assert build("possible", event, airports).subject == (
        "[GFDM] Possible diversion · VY3000 BCN→PMI, estimated VLC (medium)"
    )
    event, airports = sample("holding")
    assert "circling near PMI" in build("holding", event, airports).subject
    event, airports = sample("confirmed")
    msg = build("confirmed", event, airports)
    assert msg.subject == "[GFDM] Confirmed diversion · VY3000 BCN→PMI to VLC"
    assert "Flightradar24" in msg.text and "not confirmed" not in msg.text


def test_flight_without_number_uses_the_callsign():
    assert fr24_link(None, "VLG 3000", None) == "https://www.flightradar24.com/data/flights/vlg3000"


def test_a_failed_send_is_stored_not_raised():
    def broken(msg):
        raise RuntimeError("SES said no")

    errors = {}
    event, airports = sample("possible")
    assert not notify.deliver(broken, build("possible", event, airports), errors)
    assert errors == {"email:possible": "RuntimeError: SES said no"}


def test_off_without_addresses():
    from app.config import Settings

    assert notify.ses_mailer(Settings(_env_file=None)) is None
