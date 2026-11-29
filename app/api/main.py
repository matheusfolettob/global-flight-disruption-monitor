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
    AirlineAdd,
    AirlineItem,
    AirlineUpdate,
    AlertDetail,
    AlertItem,
    CatalogAirline,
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
    active_method = runtime.active_method(session, settings)
    enabled = runtime.enabled_airlines(session, settings)
    result = queries.summary(session, runtime.same_data_methods(active_method), enabled)
    # Same flights as the map's "All airborne": airborne, enabled airlines, latest data.
    result.flights_tracked = len(_live_flights(session, settings, active_method))
    # FR24 meter in every method: the number when there is one, else the reason.
    result.fr24_credits_24h = fr24_credits_24h(settings, session)
    result.fr24_credit_cap = settings.fr24_daily_credit_cap or None
    result.fr24_credits_month = fr24_credits_month(settings, session)
    result.fr24_monthly_allowance = settings.fr24_monthly_allowance or None
    result.fr24_credits_note = fr24_credits_note(settings, session)
    result.collection_method = active_method
    result.next_cycle_at, result.next_follow_up_at = runtime.schedule(session)
    if runtime.opensky_configured(settings):
        remaining, at = runtime.opensky_remaining(session)
        result.opensky_credits_remaining = remaining
        result.opensky_remaining_at = at
        result.opensky_daily_credits = settings.opensky_daily_credits
        result.opensky_credit_reserve = settings.opensky_credit_reserve
    return result


def _method_options(session, settings) -> list[CollectionMethodOption]:
    fr24_every = runtime.interval_minutes(session, settings, runtime.FR24)
    sim_every = runtime.interval_minutes(session, settings, runtime.SIMULATOR)
    fr24_day = runtime.fr24_credits_per_day(fr24_every)

    def fr24_per_hour(flights: int) -> int:
        return flights * runtime.FR24_FULL_CREDITS_PER_FLIGHT * 60 // fr24_every

    fast_every = settings.fr24_fast_interval_minutes
    fast_per_hour = runtime.FR24_FOLLOW_UP_CREDITS * 60 // fast_every if fast_every else 0
    cap = settings.fr24_daily_credit_cap or None
    cap_text = (
        f" Collection pauses at the daily cap of {cap:,}"
        + (", before the day ends." if cap and fr24_day > cap else ".")
        if cap
        else ""
    )
    hybrid_day = 1000  # new flights once (~700 a day) plus suspects; barely depends on interval
    options = [
        (
            runtime.FR24,
            "Flightradar24 only",
            f"Full search every {fr24_every} min: live position of every Vueling flight in the "
            "air, so every plane is on the map and diversions are detected in flight. A flight "
            "with a possible or confirmed diversion is read again every "
            f"{settings.fr24_fast_interval_minutes} min until it lands.",
            f"About {runtime.FR24_FULL_CREDITS_PER_FLIGHT} FR24 credits per flight in the air "
            f"per cycle: about {fr24_per_hour(20):,}/h with 20 flights in the air (night), "
            f"{fr24_per_hour(100):,}/h with 100 (day). Plus about "
            f"{fast_per_hour:,}/h for each flight being followed every minute.{cap_text}",
            fr24_every,
            fr24_day,
        ),
        (
            runtime.HYBRID,
            "Flightradar24 + OpenSky",
            f"OpenSky positions every {settings.opensky_interval_minutes} min for the map and "
            f"trajectory detection. Every {fr24_every} min, Flightradar24 finds new flights "
            "once and then reads only suspicious flights.",
            f"About {hybrid_day:,} FR24 credits a day plus about 2,900 of the 4,000 free "
            "OpenSky credits a day.",
            fr24_every,
            hybrid_day,
        ),
        (
            runtime.SIMULATOR,
            "Simulator",
            f"Simulated flights and diversions every {sim_every} min, no real data.",
            "No credits.",
            sim_every,
            None,
        ),
    ]
    out = []
    for method_id, label, description, note, every, per_day in options:
        reason = runtime.unavailable_reason(settings, method_id)
        out.append(
            CollectionMethodOption(
                id=method_id,
                label=label,
                description=description,
                credits_note=note,
                available=reason is None,
                unavailable_reason=reason,
                interval_minutes=every,
                min_interval_minutes=runtime.MIN_INTERVAL,
                max_interval_minutes=runtime.MAX_INTERVAL,
                fr24_credits_per_day=per_day,
                fr24_daily_credit_cap=cap if per_day is not None else None,
            )
        )
    return out


@app.get("/collection-method")
def get_collection_method(session: SessionDep) -> CollectionMethodState:
    """Active collection method and the ones that can be picked (dashboard selector)."""
    settings = get_settings()
    return CollectionMethodState(
        active=runtime.active_method(session, settings),
        options=_method_options(session, settings),
    )


@app.put("/collection-method")
def set_collection_method(
    change: CollectionMethodChange, session: SessionDep
) -> CollectionMethodState:
    """Pick the collection method (and optionally its interval); used from the next cycle."""
    settings = get_settings()
    options = {o.id: o for o in _method_options(session, settings)}
    if change.method not in options:
        raise HTTPException(status_code=400, detail=f"unknown method '{change.method}'")
    if not options[change.method].available:
        raise HTTPException(status_code=409, detail=options[change.method].unavailable_reason)
    if change.interval_minutes is not None:
        if not runtime.MIN_INTERVAL <= change.interval_minutes <= runtime.MAX_INTERVAL:
            raise HTTPException(
                status_code=400,
                detail=f"interval must be {runtime.MIN_INTERVAL} to {runtime.MAX_INTERVAL} min",
            )
        runtime.set_interval(session, change.method, change.interval_minutes)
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
    Active alerts default to the active method's kind of data (simulated or real, never mixed);
    ``method=all`` shows every one.
    """
    settings = get_settings()
    methods = None
    # Airlines turned off in the dashboard are hidden (``method=all`` shows everything).
    airlines = None if method == "all" else runtime.enabled_airlines(session, settings)
    if method == "all":
        method = None
    elif method is None and status == AlertStatus.ACTIVE:
        methods = runtime.same_data_methods(runtime.active_method(session, settings))
    return queries.list_alerts(
        session, status, airline, date_from, date_to, limit, method, methods, airlines
    )


@app.get("/alerts/{alert_id}")
def get_alert(alert_id: uuid.UUID, session: SessionDep) -> AlertDetail:
    """Alert detail: track, timeline and evidence."""
    detail = queries.get_alert(session, alert_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="alert not found")
    return detail


@app.get("/flights/live")
def live_flights(
    session: SessionDep,
    max_age_minutes: Annotated[int | None, Query(ge=1, le=360)] = None,
    method: str | None = None,
) -> list[LiveFlight]:
    """Every tracked flight that is airborne, with its latest position (dashboard map).

    By default, the flights seen since the last full cycle (and extra searches after it): the
    same flights that "Tracked flights" counts. ``max_age_minutes`` instead keeps every
    position that recent. Only flights of the active method's kind of data: simulated flights
    never show on the map while real data is being collected, and the other way round.
    ``method`` picks another one; ``method=all`` shows every flight.
    """
    if method == "all":
        return queries.live_flights(session, max_age_minutes or 45)
    settings = get_settings()
    return _live_flights(session, settings, method, max_age_minutes)


def _live_flights(
    session: Session, settings, method: str | None = None, max_age_minutes: int | None = None
) -> list[LiveFlight]:
    method = method or runtime.active_method(session, settings)
    since = None if max_age_minutes else queries.last_full_run_at(session, method)
    return queries.live_flights(
        session,
        max_age_minutes or 45,
        runtime.position_providers(method),
        runtime.enabled_airlines(session, settings),
        since=since,
    )


@app.get("/flights/{flight_id}/track")
def flight_track(flight_id: uuid.UUID, session: SessionDep) -> list[PositionOut]:
    """All stored positions of a flight, oldest first (path of a flight without an alert)."""
    return queries.flight_track(session, flight_id)


# --- Airlines monitored ----------------------------------------------------------------


def _airline_items(session: Session) -> list[AirlineItem]:
    settings = get_settings()
    method = runtime.active_method(session, settings)
    every = runtime.interval_minutes(session, settings, method)
    status = runtime.airline_status(session)
    out = []
    for a in runtime.get_airlines(session, settings):
        st = status.get(a["icao"]) or {}
        flights = st.get("flights")
        per_hour = None
        if flights is not None and method == runtime.FR24:
            per_hour = flights * runtime.FR24_FULL_CREDITS_PER_FLIGHT * 60 // every
        elif method == runtime.SIMULATOR:
            per_hour = 0
        out.append(
            AirlineItem(
                **a,
                last_fetched_at=st.get("searched_at"),
                flights_in_air=flights,
                credits_per_hour=per_hour,
            )
        )
    return out


def _airline(session: Session, icao: str) -> AirlineItem:
    for item in _airline_items(session):
        if item.icao == icao.upper():
            return item
    raise HTTPException(status_code=404, detail=f"airline {icao.upper()} is not in the list")


@app.get("/airlines")
def list_airlines(session: SessionDep) -> list[AirlineItem]:
    """Airlines monitored, with on/off, the last search and the estimated cost per hour."""
    return _airline_items(session)


@app.get("/airlines/catalog")
def airline_catalog() -> list[CatalogAirline]:
    """Known airlines to suggest; any other 3-letter ICAO code can be added too."""
    return [
        CatalogAirline(icao=icao, iata=iata, name=name)
        for icao, (iata, name) in sorted(runtime.CATALOG.items(), key=lambda x: x[1][1])
    ]


@app.post("/airlines", status_code=201)
def add_airline(change: AirlineAdd, session: SessionDep) -> AirlineItem:
    """Add an airline by IATA (catalog) or ICAO code; it is searched within a minute."""
    icao = runtime.resolve_airline(change.code)
    if icao is None:
        raise HTTPException(status_code=400, detail=f"unknown airline code '{change.code}'")
    items = runtime.get_airlines(session, get_settings())
    if any(i["icao"] == icao for i in items):
        raise HTTPException(status_code=409, detail=f"airline {icao} is already in the list")
    runtime.save_airlines(session, [*items, {"icao": icao, "enabled": True}])
    session.commit()
    return _airline(session, icao)


@app.patch("/airlines/{icao}")
def update_airline(icao: str, change: AirlineUpdate, session: SessionDep) -> AirlineItem:
    """Turn an airline on or off: off hides it from the search, the map and the alerts."""
    items = runtime.get_airlines(session, get_settings())
    if not any(i["icao"] == icao.upper() for i in items):
        raise HTTPException(status_code=404, detail=f"airline {icao.upper()} is not in the list")
    for i in items:
        if i["icao"] == icao.upper():
            i["enabled"] = change.enabled
    runtime.save_airlines(session, items)
    session.commit()
    return _airline(session, icao)


@app.delete("/airlines/{icao}", status_code=204)
def delete_airline(icao: str, session: SessionDep) -> None:
    items = runtime.get_airlines(session, get_settings())
    if not any(i["icao"] == icao.upper() for i in items):
        raise HTTPException(status_code=404, detail=f"airline {icao.upper()} is not in the list")
    runtime.save_airlines(session, [i for i in items if i["icao"] != icao.upper()])
    session.commit()


# Must come last: the dashboard answers every path the API routes above don't.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="dashboard")
