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
    vertical_rate_fpm: int | None = None


class FlightDetails(BaseModel):
    """What the provider says about the flight and the aircraft, from its latest data.

    Each field is null when the provider did not send it."""

    callsign: str | None = None
    registration: str | None = None
    """Aircraft registration, e.g. "EC-MLD"."""
    aircraft_type: str | None = None
    """ICAO aircraft type code, e.g. "A320"."""
    squawk: str | None = None
    takeoff_at: datetime | None = None
    eta: datetime | None = None
    """Estimated arrival, as the provider sends it."""
    source: str | None = None
    """Where the latest position came from: "fr24", "opensky" or "simulator"."""


class Summary(BaseModel):
    flights_tracked: int
    """Airborne flights of the enabled airlines in the latest data: the map's "All airborne"."""
    active_alerts: int
    last_cycle_at: datetime | None
    last_cycle_status: str | None
    fr24_credits_24h: int | None = None
    """FR24 credits spent in the last 24 h (FR24 /api/usage), with any collection method.

    When a call fails, the last known number (saved in the database); None without a token or
    before the first good reading."""
    fr24_credit_cap: int | None = None
    """Daily cap set in FR24_DAILY_CREDIT_CAP; collection pauses when it is reached."""
    fr24_credits_month: int | None = None
    """FR24 credits spent in the last 30 days (FR24 /api/usage?period=30d)."""
    fr24_monthly_allowance: int | None = None
    """Credits the FR24 plan gives per month (FR24_MONTHLY_ALLOWANCE)."""
    fr24_credits_note: str | None = None
    """Why the FR24 meter has no number (no token, usage call failed); None when it has one."""
    collection_method: str | None = None
    """Collection method the next cycle uses: fr24, hybrid or simulator."""
    last_cycle_credits: int | None = None
    """Estimated FR24 credits of the last full cycle: the sum of all its calls."""
    credits_last_hour: int | None = None
    """Estimated FR24 credits of every cycle in the last hour, 1-minute follow-ups included."""
    next_cycle_at: datetime | None = None
    """When the worker runs the next full cycle (UTC); in the past: on the next 1-minute tick."""
    next_follow_up_at: datetime | None = None
    """Next 1-minute follow-up of flights in possible/confirmed diversion; None when none."""
    opensky_credits_remaining: int | None = None
    """OpenSky credits left today (X-Rate-Limit-Remaining of the last call); None if unknown."""
    opensky_daily_credits: int | None = None
    """OpenSky daily allowance (OPENSKY_DAILY_CREDITS); shown only when OpenSky is configured."""
    opensky_credit_reserve: int | None = None
    """Positions pause when fewer OpenSky credits than this are left today."""
    opensky_remaining_at: datetime | None = None


class AlertItem(FlightDetails):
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
    collection_method: str | None = None
    """Method active when the event was detected (fr24, hybrid, simulator); None for older ones."""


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


class LiveFlight(FlightDetails):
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
    collection_method: str | None = None
    """Method that produced the latest position: hybrid when it came from OpenSky."""


class CollectionMethodOption(BaseModel):
    id: str
    label: str
    description: str
    credits_note: str
    available: bool
    unavailable_reason: str | None
    interval_minutes: int
    """Current cycle interval; both Flightradar24 methods share one interval."""
    min_interval_minutes: int
    max_interval_minutes: int
    fr24_credits_per_day: int | None
    """Estimated FR24 credits a day at this interval (None for the simulator)."""
    fr24_daily_credit_cap: int | None
    """Collection pauses when the last 24 h reach this, whatever the interval."""


class CollectionMethodState(BaseModel):
    active: str
    options: list[CollectionMethodOption]


class CollectionMethodChange(BaseModel):
    method: str
    interval_minutes: int | None = None
    """Optional: new cycle interval for this method (1 to 120 min)."""


class AirlineItem(BaseModel):
    icao: str
    """ICAO code, used to search FR24 (VLG)."""
    iata: str | None
    """IATA code, what the screen shows (VY); None for an airline outside the catalog."""
    name: str
    enabled: bool
    last_fetched_at: datetime | None
    """When it was last searched (Flightradar24 only)."""
    flights_in_air: int | None
    """Flights in the air in that search."""
    credits_per_hour: int | None
    """Estimated FR24 credits per hour for this airline with the active method and interval."""


class CatalogAirline(BaseModel):
    icao: str
    iata: str
    name: str


class AirlineAdd(BaseModel):
    code: str
    """IATA (from the catalog) or ICAO code."""


class AirlineUpdate(BaseModel):
    enabled: bool
