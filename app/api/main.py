"""Dashboard API (FastAPI). Read-only: the worker is the only writer.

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
from app.api.credits import fr24_credits_24h, fr24_credits_month
from app.api.schemas import AlertDetail, AlertItem, LiveFlight, PositionOut, Summary
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.domain.enums import AlertStatus
from app.repositories import queries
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
    if settings.provider == "flightradar24":
        result.fr24_credits_24h = fr24_credits_24h(settings)
        result.fr24_credit_cap = settings.fr24_daily_credit_cap or None
        result.fr24_credits_month = fr24_credits_month(settings)
        result.fr24_monthly_allowance = settings.fr24_monthly_allowance or None
    return result


@app.get("/alerts")
def list_alerts(
    session: SessionDep,
    status: AlertStatus | None = None,
    airline: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> list[AlertItem]:
    """Active alerts (``status=active``) or history (``status=closed``), with filters (Q21)."""
    return queries.list_alerts(session, status, airline, date_from, date_to, limit)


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
