"""Dashboard API (FastAPI). Read-only except the collection method picked in the dashboard;
the worker writes everything else.

Also serves the dashboard itself (static files in ``app/web``) at ``/``.
"""

import uuid
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app import __version__
from app.api.credits import fr24_credits_24h, fr24_credits_month, fr24_credits_note
from app.api.schemas import (
    AlertDetail,
    AlertItem,
    CollectionMethodChange,
    CollectionMethodOption,
    CollectionMethodState,
    LiveFlight,
    PositionOut,
    Summary,
)
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.domain.enums import AlertStatus
from app.repositories import queries, runtime
from app.repositories.db import get_session

setup_logging()

app = FastAPI(title="Global Flight Disruption Monitor", version=__version__)

SessionDep = Annotated[Session, Depends(get_session)]
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/summary")
def summary(session: SessionDep) -> Summary:
    """Header counters: tracked flights, active alerts, last cycle and FR24 credits."""
    settings = get_settings()
    result = queries.summary(session)
    # FR24 meter in every method: the number when there is one, else the reason.
    result.fr24_credits_24h = fr24_credits_24h(settings)
    result.fr24_credit_cap = settings.fr24_daily_credit_cap or None
    result.fr24_credits_month = fr24_credits_month(settings)
    result.fr24_monthly_allowance = settings.fr24_monthly_allowance or None
    result.fr24_credits_note = fr24_credits_note(settings)
    result.collection_method = runtime.active_method(session, settings)
    if runtime.opensky_configured(settings):
        remaining, at = runtime.opensky_remaining(session)
        result.opensky_credits_remaining = remaining
        result.opensky_remaining_at = at
        result.opensky_daily_credits = settings.opensky_daily_credits
        result.opensky_credit_reserve = settings.opensky_credit_reserve
    return result


def _method_options(settings) -> list[CollectionMethodOption]:
    every = settings.polling_interval_minutes
    options = [
        (
            runtime.FR24,
            "Flightradar24 only",
            f"Every {every} min, Flightradar24 flight summary for every Vueling flight in the air. "
            "Positions only at each cycle, so the map moves every few minutes.",
            f"About 2 FR24 credits per flight in the air every {every} min "
            f"(about 10,000/day with all Vueling); daily cap {settings.fr24_daily_credit_cap}.",
        ),
        (
            runtime.HYBRID,
            "Flightradar24 + OpenSky",
            f"OpenSky positions every {settings.opensky_interval_minutes} min for the map and "
            "trajectory detection; Flightradar24 finds each flight once and then reads only "
            "suspicious flights.",
            "About 1,000 FR24 credits/day plus about 2,900 of the 4,000 free OpenSky credits/day.",
        ),
    ]
    if settings.provider == "simulator":
        options.append(
            (
                runtime.SIMULATOR,
                "Simulator",
                "Simulated flights and diversions, no real data.",
                "No credits.",
            )
        )
    out = []
    for method_id, label, description, note in options:
        reason = runtime.unavailable_reason(settings, method_id)
        out.append(
            CollectionMethodOption(
                id=method_id,
                label=label,
                description=description,
                credits_note=note,
                available=reason is None,
                unavailable_reason=reason,
            )
        )
    return out


@app.get("/collection-method")
def get_collection_method(session: SessionDep) -> CollectionMethodState:
    """Active collection method and the ones that can be picked (dashboard selector)."""
    settings = get_settings()
    return CollectionMethodState(
        active=runtime.active_method(session, settings), options=_method_options(settings)
    )


@app.put("/collection-method")
def set_collection_method(
    change: CollectionMethodChange, session: SessionDep
) -> CollectionMethodState:
    """Pick the collection method; the worker uses it from its next cycle."""
    settings = get_settings()
    options = {o.id: o for o in _method_options(settings)}
    if change.method not in options:
        raise HTTPException(status_code=400, detail=f"unknown method '{change.method}'")
    if not options[change.method].available:
        raise HTTPException(status_code=409, detail=options[change.method].unavailable_reason)
    if change.method != runtime.SIMULATOR:
        runtime.set_value(session, runtime.COLLECTION_METHOD, change.method)
        session.commit()
    return get_collection_method(session)


@app.get("/alerts")
def list_alerts(
    session: SessionDep,
    status: AlertStatus | None = None,
    airline: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
    method: str | None = None,
) -> list[AlertItem]:
    """Active alerts (``status=active``) or history (``status=closed``), with filters (Q21).

    ``method`` keeps only alerts detected with that collection method (fr24, hybrid, simulator).
    """
    return queries.list_alerts(session, status, airline, date_from, date_to, limit, method)


@app.get("/alerts/{alert_id}")
def get_alert(alert_id: uuid.UUID, session: SessionDep) -> AlertDetail:
    """Alert detail: track, timeline and evidence."""
    detail = queries.get_alert(session, alert_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="alert not found")
    return detail


@app.get("/flights/live")
def live_flights(
    session: SessionDep, max_age_minutes: Annotated[int, Query(ge=1, le=360)] = 45
) -> list[LiveFlight]:
    """Every tracked flight that is airborne, with its latest position (dashboard map)."""
    return queries.live_flights(session, max_age_minutes)


@app.get("/flights/{flight_id}/track")
def flight_track(flight_id: uuid.UUID, session: SessionDep) -> list[PositionOut]:
    """All stored positions of a flight, oldest first (path of a flight without an alert)."""
    return queries.flight_track(session, flight_id)


# Must come last: the dashboard answers every path the API routes above don't.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="dashboard")
