"""Database tables. Times are stored in UTC.

airports         reference: large and medium airports (OurAirports)
flights          one row per flight in the FR24 list (B19)
positions        what Wingbits saw of a flight: snapshot, watch or path (B20)
watches          flights followed every 2 minutes, and why (B20)
events           one alert per flight (Possible -> Confirmed -> Landed -> Closed)
runs             one row per job run: listing, snapshot, watch, closure
closure_days     the daily closure of each UTC day (B21)
closure_flights  each flight of a closed day: how it was settled and our outcome
source_usage     what each source has spent in its day or month
"""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AirportRow(Base):
    """OurAirports, large and medium airports with an ICAO code (candidate alternates)."""

    __tablename__ = "airports"
    icao: Mapped[str] = mapped_column(String(4), primary_key=True)
    iata: Mapped[str | None] = mapped_column(String(3))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    country: Mapped[str | None] = mapped_column(String(2))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)


class FlightRow(Base):
    """One flight of the FR24 list. FR24's facts, plus the arrival Wingbits saw (if any)."""

    __tablename__ = "flights"
    __table_args__ = (
        Index("ix_flights_day", "service_date"),
        Index("ix_flights_registration", "registration", "first_seen"),
        Index("ix_flights_icao24", "icao24"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fr24_id: Mapped[str] = mapped_column(String(16), unique=True)
    service_date: Mapped[date] = mapped_column(Date)
    """UTC day of ``first_seen``: the day the closure counts the flight in."""
    airline_icao: Mapped[str] = mapped_column(String(4))
    callsign: Mapped[str | None] = mapped_column(String(12))
    flight_number: Mapped[str | None] = mapped_column(String(12))
    registration: Mapped[str | None] = mapped_column(String(12))
    icao24: Mapped[str | None] = mapped_column(String(8))
    aircraft_type: Mapped[str | None] = mapped_column(String(8))
    origin_icao: Mapped[str | None] = mapped_column(String(4))
    destination_icao: Mapped[str | None] = mapped_column(String(4))
    """Planned destination."""
    actual_destination_icao: Mapped[str | None] = mapped_column(String(4))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    takeoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    landed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended: Mapped[bool] = mapped_column(Boolean, default=False)
    listed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    departed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """First time Wingbits saw it airborne: the takeoff, when FR24 did not give one."""
    arrived_icao: Mapped[str | None] = mapped_column(String(4))
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Seen by Wingbits on the ground at an airport after flying (our own observation)."""


class PositionRow(Base):
    __tablename__ = "positions"
    __table_args__ = (
        UniqueConstraint("flight_id", "observed_at", "kind"),
        Index("ix_positions_flight_time", "flight_id", "observed_at"),
        Index("ix_positions_run", "run_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(8))  # snapshot, watch, path
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    on_ground: Mapped[bool] = mapped_column(Boolean)
    altitude_ft: Mapped[int | None] = mapped_column(Integer)
    ground_speed_kt: Mapped[int | None] = mapped_column(Integer)
    heading_deg: Mapped[int | None] = mapped_column(Integer)
    vertical_rate_fpm: Mapped[int | None] = mapped_column(Integer)
    squawk: Mapped[str | None] = mapped_column(String(4))


class WatchRow(Base):
    """A flight followed every 2 minutes: opened by a clue or an alert, closed when clear."""

    __tablename__ = "watches"
    __table_args__ = (Index("ix_watches_open", "ended_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(24))
    detail: Mapped[str] = mapped_column(String(300), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_clue_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(24))


class EventRow(Base):
    """One occurrence per flight. ``history`` keeps every change; ``evidence`` the reasons."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_state", "state"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flight_id: Mapped[int] = mapped_column(
        ForeignKey("flights.id", ondelete="CASCADE"), unique=True
    )
    callsign: Mapped[str] = mapped_column(String(12))
    flight_number: Mapped[str | None] = mapped_column(String(12))
    icao24: Mapped[str | None] = mapped_column(String(8))
    origin_icao: Mapped[str | None] = mapped_column(String(4))
    planned_destination_icao: Mapped[str | None] = mapped_column(String(4))
    state: Mapped[str] = mapped_column(String(12))
    kind: Mapped[str] = mapped_column(String(20))
    airport_icao: Mapped[str | None] = mapped_column(String(4))
    basis: Mapped[str | None] = mapped_column(String(12))
    confidence: Mapped[float] = mapped_column(Float, default=0)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    landed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    landed_icao: Mapped[str | None] = mapped_column(String(4))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closure: Mapped[str | None] = mapped_column(String(32))
    last_data_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    history: Mapped[list] = mapped_column(JSON, default=list)


class RunRow(Base):
    """One run of a job. ``stats`` holds the job's counts, ``spent`` what it cost per source."""

    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_job_time", "job", "started_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(12))  # listing, snapshot, watch, closure
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    spent: Mapped[dict] = mapped_column(JSON, default=dict)
    errors: Mapped[dict] = mapped_column(JSON, default=dict)


class ClosureDayRow(Base):
    """The closure of one UTC day: how its flights were settled and what we caught (B21)."""

    __tablename__ = "closure_days"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    airline: Mapped[str] = mapped_column(String(8), primary_key=True)
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    flights: Mapped[int] = mapped_column(Integer, default=0)
    settled_free: Mapped[int] = mapped_column(Integer, default=0)
    """Settled by the chain or by our own arrival: no FR24 call."""
    checked: Mapped[int] = mapped_column(Integer, default=0)
    """Looked up on FR24 (broken chain, no next flight, or an alert)."""
    unsettled: Mapped[int] = mapped_column(Integer, default=0)
    diverted: Mapped[int] = mapped_column(Integer, default=0)
    returned: Mapped[int] = mapped_column(Integer, default=0)
    detected: Mapped[int] = mapped_column(Integer, default=0)
    late: Mapped[int] = mapped_column(Integer, default=0)
    missed: Mapped[int] = mapped_column(Integer, default=0)
    false_alarms: Mapped[int] = mapped_column(Integer, default=0)
    coverage_pct: Mapped[float | None] = mapped_column(Float)
    credits: Mapped[int] = mapped_column(Integer, default=0)
    complete: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(String(400))


class ClosureFlightRow(Base):
    """One flight of a closed day (B21)."""

    __tablename__ = "closure_flights"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    flight_id: Mapped[int] = mapped_column(
        ForeignKey("flights.id", ondelete="CASCADE"), primary_key=True
    )
    settled_by: Mapped[str] = mapped_column(String(12))
    """chain, arrival (seen on the ground), fr24, or none (could not be settled)."""
    chain: Mapped[str] = mapped_column(String(16))
    """linked, broken, no_next, no_registration."""
    next_origin_icao: Mapped[str | None] = mapped_column(String(4))
    actual_icao: Mapped[str | None] = mapped_column(String(4))
    category: Mapped[str] = mapped_column(String(10))  # normal, diverted, returned, unknown
    outcome: Mapped[str] = mapped_column(String(12))
    """detected, late, missed, false_alarm, ok, unknown."""
    event_id: Mapped[int | None] = mapped_column(Integer)
    lead_minutes: Mapped[float | None] = mapped_column(Float)
    """Minutes between our first alert and the landing (positive = before landing)."""
    airport_right: Mapped[bool | None] = mapped_column(Boolean)
    snapshots: Mapped[int] = mapped_column(Integer, default=0)
    """Snapshots taken while the flight was expected in the air."""
    seen: Mapped[int] = mapped_column(Integer, default=0)
    """Of those, the ones in which Wingbits saw it."""
    coverage_pct: Mapped[float | None] = mapped_column(Float)


class SourceUsageRow(Base):
    """What each source has spent in its current day or month, so a restart forgets nothing."""

    __tablename__ = "source_usage"
    source: Mapped[str] = mapped_column(String(12), primary_key=True)
    period_key: Mapped[str] = mapped_column(String(10), primary_key=True)
    unit: Mapped[str] = mapped_column(String(10))
    used: Mapped[float] = mapped_column(Float, default=0)
    limit: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
