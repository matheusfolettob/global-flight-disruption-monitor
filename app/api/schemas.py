"""Dashboard API response shapes. All times are UTC (D23)."""

import uuid
from datetime import date, datetime

from pydantic import BaseModel


class AirportOut(BaseModel):
    icao: str
    iata: str | None
    name: str
    latitude: float
    longitude: float


class PositionOut(BaseModel):
    observed_at: datetime
    latitude: float
    longitude: float
    altitude_ft: int | None
    on_ground: bool | None
    ground_speed_kt: int | None = None
    heading_deg: int | None = None


class Summary(BaseModel):
    flights_tracked: int
    """Flights the last cycle received from the provider (dashboard counter, Q20)."""
    active_alerts: int
    last_cycle_at: datetime | None
    last_cycle_status: str | None
    fr24_credits_24h: int | None = None
    """FR24 credits spent in the last 24 h (FR24 /api/usage); None when FR24 is not in use."""
    fr24_credit_cap: int | None = None
    """Daily cap set in FR24_DAILY_CREDIT_CAP; collection pauses when it is reached."""
    fr24_credits_month: int | None = None
    """FR24 credits spent in the last 30 days (FR24 /api/usage?period=30d)."""
    fr24_monthly_allowance: int | None = None
    """Credits the FR24 plan gives per month (FR24_MONTHLY_ALLOWANCE)."""


class AlertItem(BaseModel):
    id: uuid.UUID
    status: str
    airline_code: str
    flight_number: str
    operational_date: date
    event_type: str
    state: str
    origin: AirportOut
    planned_destination: AirportOut | None
    candidate_airport: AirportOut | None
    candidate_confirmed: bool
    """False when the airport is only estimated from the trajectory: never show it as confirmed."""
    confidence: float | None
    confidence_band: str | None
    actual_landing_airport: AirportOut | None
    actual_landing_at: datetime | None
    detected_at: datetime
    opened_at: datetime
    closes_at: datetime | None
    closed_at: datetime | None
    closure_reason: str | None
    last_data_at: datetime | None
    """Latest data received for the flight; the dashboard shows 'updated X min ago' (Q18)."""
    position: PositionOut | None


class StateChangeOut(BaseModel):
    changed_at: datetime
    from_state: str | None
    to_state: str
    candidate_icao: str | None
    candidate_confirmed: bool
    confidence: float | None
    reason: str


class EvidenceOut(BaseModel):
    kind: str
    source: str
    observed_at: datetime
    airport_icao: str | None
    description: str


class AlertDetail(AlertItem):
    track: list[PositionOut]
    timeline: list[StateChangeOut]
    evidence: list[EvidenceOut]


class LiveFlight(BaseModel):
    """A flight that is airborne in its latest data, for the dashboard map (all tracked flights)."""

    flight_id: uuid.UUID
    airline_code: str
    flight_number: str
    origin: AirportOut
    planned_destination: AirportOut | None
    position: PositionOut
    alert_id: uuid.UUID | None
    """The flight's active alert, if any; the map colors the plane by the alert's phase."""
    alert_state: str | None
