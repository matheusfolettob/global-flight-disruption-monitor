"""Database tables. Times are stored in UTC."""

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


class RouteRowTable(Base):
    """Planned routes of the monitored airlines, from the daily routes file."""

    __tablename__ = "routes"
    callsign: Mapped[str] = mapped_column(String(12), primary_key=True)
    airline_icao: Mapped[str | None] = mapped_column(String(4))
    number: Mapped[str | None] = mapped_column(String(12))
    airport_codes: Mapped[str] = mapped_column(String(80))
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FlightRow(Base):
    """One flight per callsign and UTC day."""

    __tablename__ = "flights"
    __table_args__ = (UniqueConstraint("callsign", "service_date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    callsign: Mapped[str] = mapped_column(String(12))
    service_date: Mapped[date] = mapped_column(Date)
    airline_icao: Mapped[str | None] = mapped_column(String(4))
    flight_number: Mapped[str | None] = mapped_column(String(12))
    icao24: Mapped[str | None] = mapped_column(String(8))
    origin_icao: Mapped[str | None] = mapped_column(String(4))
    destination_icao: Mapped[str | None] = mapped_column(String(4))
    route_source: Mapped[str | None] = mapped_column(String(12))
    route_plausible: Mapped[bool | None] = mapped_column(Boolean)
    fr24_id: Mapped[str | None] = mapped_column(String(16))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PositionRow(Base):
    __tablename__ = "positions"
    __table_args__ = (
        UniqueConstraint("flight_id", "source", "observed_at"),
        Index("ix_positions_flight_time", "flight_id", "observed_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(12))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    on_ground: Mapped[bool] = mapped_column(Boolean)
    altitude_ft: Mapped[int | None] = mapped_column(Integer)
    ground_speed_kt: Mapped[int | None] = mapped_column(Integer)
    heading_deg: Mapped[int | None] = mapped_column(Integer)
    vertical_rate_fpm: Mapped[int | None] = mapped_column(Integer)
    squawk: Mapped[str | None] = mapped_column(String(4))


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


class SourceUsageRow(Base):
    """What each source has spent in its current day or month, so a restart forgets nothing."""

    __tablename__ = "source_usage"
    source: Mapped[str] = mapped_column(String(12), primary_key=True)
    period_key: Mapped[str] = mapped_column(String(10), primary_key=True)
    unit: Mapped[str] = mapped_column(String(10))
    used: Mapped[float] = mapped_column(Float, default=0)
    limit: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CycleRow(Base):
    """One pass of the cycle: when, which source answered, counts and errors."""

    __tablename__ = "cycles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    position_source: Mapped[str | None] = mapped_column(String(12))
    aircraft: Mapped[int] = mapped_column(Integer, default=0)
    new_routes: Mapped[int] = mapped_column(Integer, default=0)
    positions_added: Mapped[int] = mapped_column(Integer, default=0)
    confirmations: Mapped[int] = mapped_column(Integer, default=0)
    events_changed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[dict] = mapped_column(JSON, default=dict)
    route_checks: Mapped[dict | None] = mapped_column(JSON, default=dict)
    """Suspects whose route was checked with FR24, corrected, or held (B11)."""


class WatchRow(Base):
    """A single flight followed on request (any airline), by callsign, until it expires."""

    __tablename__ = "watched"
    callsign: Mapped[str] = mapped_column(String(12), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
