from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.domain.enums import ClosureReason, ConfidenceBand, EventState, EventType, ValueSource
from app.domain.models import (
    Airport,
    FlightEvent,
    FlightKey,
    alert_closes_at,
    can_transition,
    confidence_band,
)

NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
KEY = FlightKey(
    airline_code="LA", flight_number="3001", operational_date=date(2026, 11, 28), origin_icao="SBGR"
)


def make_event(**overrides) -> FlightEvent:
    data = {
        "flight_key": KEY,
        "type": EventType.DIVERSION,
        "state": EventState.POSSIBLE,
        "planned_destination_icao": "SBRJ",
        "detected_at": NOW,
    }
    data.update(overrides)
    return FlightEvent(**data)


def test_inferred_candidate_is_not_confirmed():
    event = make_event(candidate_airport_icao="SBGL", candidate_airport_source=ValueSource.INFERRED)
    assert not event.candidate_is_confirmed


def test_observed_candidate_is_confirmed():
    event = make_event(candidate_airport_icao="SBGL", candidate_airport_source=ValueSource.OBSERVED)
    assert event.candidate_is_confirmed


def test_candidate_requires_source():
    with pytest.raises(ValidationError):
        make_event(candidate_airport_icao="SBGL")


def test_landed_requires_actual_landing():
    with pytest.raises(ValidationError):
        make_event(state=EventState.LANDED)
    event = make_event(
        state=EventState.LANDED,
        actual_landing_icao="SBGL",
        actual_landing_at=NOW,
        actual_landing_source=ValueSource.INFERRED,
    )
    assert event.is_active


def test_closed_requires_reason_and_is_inactive():
    with pytest.raises(ValidationError):
        make_event(state=EventState.CLOSED)
    event = make_event(state=EventState.CLOSED, closure_reason=ClosureReason.DISMISSED)
    assert not event.is_active


def test_naive_datetime_rejected():
    with pytest.raises(ValidationError):
        make_event(detected_at=datetime(2026, 11, 28, 18, 0))


@pytest.mark.parametrize(
    ("current", "new", "allowed"),
    [
        (EventState.POSSIBLE, EventState.CONFIRMED, True),
        (EventState.POSSIBLE, EventState.LANDED, True),
        (EventState.POSSIBLE, EventState.CLOSED, True),
        (EventState.CONFIRMED, EventState.LANDED, True),
        (EventState.CONFIRMED, EventState.POSSIBLE, False),
        (EventState.LANDED, EventState.CONFIRMED, False),
        (EventState.LANDED, EventState.CLOSED, True),
        (EventState.CLOSED, EventState.POSSIBLE, False),
    ],
)
def test_transitions(current, new, allowed):
    assert can_transition(current, new) is allowed


def test_alert_closes_30_minutes_after_actual_landing():
    landed = datetime(2026, 11, 28, 17, 42, tzinfo=UTC)
    assert alert_closes_at(landed, 30) == landed + timedelta(minutes=30)


def test_alert_closing_uses_landing_time_even_with_other_timezone():
    landed = datetime(2026, 11, 28, 14, 42, tzinfo=timezone(timedelta(hours=-3)))
    assert alert_closes_at(landed, 30) == datetime(2026, 11, 28, 18, 12, tzinfo=UTC)


def test_alert_closing_rejects_naive_datetime():
    with pytest.raises(ValueError):
        alert_closes_at(datetime(2026, 11, 28, 17, 42), 30)


def test_airport_codes_uppercased():
    airport = Airport(
        icao_code="sbgl", iata_code="gig", name="Galeão", latitude=-22.8, longitude=-43.25
    )
    assert (airport.icao_code, airport.iata_code) == ("SBGL", "GIG")


def test_datetimes_normalized_to_utc():
    local = datetime(2026, 11, 28, 15, 0, tzinfo=timezone(timedelta(hours=-3)))
    event = make_event(detected_at=local)
    assert event.detected_at.utcoffset() == timedelta(0)
    assert event.detected_at == NOW


def test_landing_airport_requires_source():
    with pytest.raises(ValidationError):
        make_event(actual_landing_icao="SBGL", actual_landing_at=NOW)


@pytest.mark.parametrize(
    ("value", "band"),
    [
        (None, None),
        (0.3, ConfidenceBand.LOW),
        (0.59, ConfidenceBand.LOW),
        (0.6, ConfidenceBand.MEDIUM),
        (0.79, ConfidenceBand.MEDIUM),
        (0.8, ConfidenceBand.HIGH),
        (1.0, ConfidenceBand.HIGH),
    ],
)
def test_confidence_band(value, band):
    assert confidence_band(value) == band
