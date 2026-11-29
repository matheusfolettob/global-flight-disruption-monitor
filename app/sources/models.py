"""Canonical models every source is translated into. Units: feet, knots, ft/min, UTC."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class AircraftState:
    """One live position of one aircraft, from any ADS-B source."""

    source: str
    icao24: str
    callsign: str | None
    latitude: float
    longitude: float
    observed_at: datetime
    on_ground: bool
    altitude_ft: int | None = None
    ground_speed_kt: int | None = None
    heading_deg: int | None = None
    vertical_rate_fpm: int | None = None
    squawk: str | None = None
    category: str | None = None

    @property
    def emergency_squawk(self) -> bool:
        """7700 general emergency, 7600 radio failure, 7500 unlawful interference."""
        return self.squawk in {"7700", "7600", "7500"}


@dataclass(frozen=True)
class Airport:
    icao: str | None
    iata: str | None = None
    name: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class Route:
    """Planned route of a flight, looked up once by callsign."""

    callsign: str
    source: str  # "routebook" or "fr24"
    origin: Airport
    destination: Airport
    stops: tuple[Airport, ...] = ()
    airline_icao: str | None = None
    flight_number: str | None = None  # e.g. "VY1234" when the source gives it
    plausible: bool | None = None
    fr24_id: str | None = None


@dataclass(frozen=True)
class FlightSummary:
    """Flightradar24 flight summary (light)."""

    fr24_id: str
    callsign: str | None
    flight: str | None
    operating_as: str | None
    registration: str | None
    aircraft_type: str | None
    icao24: str | None
    origin_icao: str | None
    planned_destination_icao: str | None
    actual_destination_icao: str | None
    takeoff_at: datetime | None
    landed_at: datetime | None
    first_seen: datetime | None
    last_seen: datetime | None
    ended: bool

    @property
    def diverted_to(self) -> str | None:
        """FR24 has no diversion flag: the actual destination differs from the planned one."""
        actual, planned = self.actual_destination_icao, self.planned_destination_icao
        if actual and planned and actual != planned:
            return actual
        return None


@dataclass(frozen=True)
class AeroFlight:
    """FlightAware AeroAPI flight."""

    fa_flight_id: str
    ident: str
    ident_icao: str | None
    ident_iata: str | None
    registration: str | None
    origin_icao: str | None
    destination_icao: str | None
    diverted: bool
    cancelled: bool
    status: str | None
    actual_off: datetime | None
    actual_on: datetime | None
    scheduled_out: datetime | None


@dataclass(frozen=True)
class TrackPoint:
    source: str
    observed_at: datetime
    latitude: float
    longitude: float
    altitude_ft: int | None = None
    ground_speed_kt: int | None = None
    heading_deg: int | None = None


@dataclass(frozen=True)
class AircraftDetails:
    icao24: str
    registration: str | None
    type_code: str | None
    model: str | None
    operator: str | None
    operator_icao: str | None
    operator_iata: str | None


@dataclass(frozen=True)
class AutopilotState:
    """Extra live fields Wingbits gives for one aircraft: what the crew selected."""

    icao24: str
    observed_at: datetime
    selected_altitude_ft: int | None
    selected_heading_deg: int | None
    baro_rate_fpm: int | None
    emergency: str | None
    nav_modes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SourceUsage:
    """What a source says we have spent and have left."""

    source: str
    unit: str
    used: float
    limit: float | None = None
    remaining: float | None = None
    resets_at: datetime | None = None
    extra: dict = field(default_factory=dict)
