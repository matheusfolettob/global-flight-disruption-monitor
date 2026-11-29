"""Stores live positions from OpenSky for the flights Flightradar24 already identified.

OpenSky state vectors only carry the callsign (e.g. VLG24CL). Flightradar24's summary gives the
same callsign together with the flight, origin and planned destination, so the FR24 provider
keeps a callsign -> flight index that this module uses to attach each position to its flight.
"""

import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain import models as d
from app.repositories import models as m

logger = logging.getLogger(__name__)

PROVIDER_CODE = "opensky"


def _provider_id(session: Session) -> uuid.UUID:
    session.execute(
        insert(m.Provider)
        .values(id=uuid.uuid4(), code=PROVIDER_CODE, name="OpenSky Network")
        .on_conflict_do_nothing(index_elements=["code"])
    )
    return session.scalar(select(m.Provider.id).where(m.Provider.code == PROVIDER_CODE))


def store_positions(
    session: Session,
    positions: dict[str, d.FlightPosition],
    callsigns: dict[str, d.FlightKey],
    now: datetime,
) -> int:
    """Insert one position per matched callsign. Returns how many flights were matched."""
    keys = {cs: callsigns[cs] for cs in positions if cs in callsigns}
    if not keys:
        return 0
    provider_id = _provider_id(session)
    origin = m.Airport
    rows = []
    for callsign, key in keys.items():
        flight_id = session.scalar(
            select(m.Flight.id)
            .join(origin, m.Flight.origin_airport_id == origin.id)
            .where(
                m.Flight.airline_code == key.airline_code,
                m.Flight.flight_number == key.flight_number,
                m.Flight.operational_date == key.operational_date,
                origin.icao_code == key.origin_icao,
            )
        )
        if flight_id is None:
            continue
        p = positions[callsign]
        rows.append(
            {
                "id": uuid.uuid4(),
                "flight_id": flight_id,
                "provider_id": provider_id,
                "observed_at": p.observed_at,
                "received_at": now,
                "latitude": p.latitude,
                "longitude": p.longitude,
                "altitude_ft": p.altitude_ft,
                "ground_speed_kt": p.ground_speed_kt,
                "heading_deg": p.heading_deg,
                "vertical_rate_fpm": p.vertical_rate_fpm,
                "on_ground": p.on_ground,
            }
        )
    if rows:
        session.execute(
            insert(m.FlightPosition)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["flight_id", "provider_id", "observed_at"])
        )
    session.commit()
    return len(rows)


def open_event_external_ids(
    session: Session, provider_code: str, states: list[str] | None = None
) -> set[str]:
    """External ids (at ``provider_code``) of flights with an event that is not closed
    (or, with ``states``, in one of those states)."""
    stmt = (
        select(m.FlightExternalId.external_id)
        .join(m.Provider, m.FlightExternalId.provider_id == m.Provider.id)
        .join(m.FlightEvent, m.FlightEvent.flight_id == m.FlightExternalId.flight_id)
        .where(m.Provider.code == provider_code)
    )
    if states:
        stmt = stmt.where(m.FlightEvent.state.in_(states))
    else:
        stmt = stmt.where(m.FlightEvent.state != "closed")
    return set(session.scalars(stmt))


def opensky_allowed(
    remaining: int | None, remaining_at: datetime | None, now: datetime, cost: int, reserve: int
) -> bool:
    """False when today's OpenSky credits would drop below the reserve.

    OpenSky resets the daily allowance at 00:00 UTC, so a count saved on an earlier UTC day no
    longer applies.
    """
    if remaining is None or remaining_at is None or remaining_at.date() != now.date():
        return True
    return remaining - cost >= reserve


def run_opensky_cycle(
    session: Session,
    client,
    callsigns: dict[str, d.FlightKey],
    prefixes: list[str],
    bbox: tuple[float, float, float, float],
    reserve: int,
    now: datetime,
) -> int | None:
    """One OpenSky call: store positions of known flights and save the credits left.

    Returns how many flights got a position, or None when skipped to keep the reserve.
    """
    from app.providers.opensky.client import credits_per_call, positions_by_callsign
    from app.repositories import runtime

    remaining, at = runtime.opensky_remaining(session)
    if not opensky_allowed(remaining, at, now, credits_per_call(*bbox), reserve):
        logger.warning("OpenSky paused: %s credits left today (reserve %s)", remaining, reserve)
        return None
    try:
        states = client.states(bbox)
    finally:
        if client.remaining is not None:
            runtime.set_value(session, runtime.OPENSKY_REMAINING, str(client.remaining))
            runtime.set_value(session, runtime.OPENSKY_REMAINING_AT, now.isoformat())
            session.commit()
    return store_positions(session, positions_by_callsign(states, prefixes), callsigns, now)
