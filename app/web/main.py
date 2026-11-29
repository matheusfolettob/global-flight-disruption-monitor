"""Dashboard: a small read-only API and one page.

    uvicorn app.web.main:app --port 8000      (docker-compose service "web")

Endpoints
- GET /api/summary          last cycle, counts, spending per source this period
- GET /api/live             latest position of each monitored flight (last 10 minutes)
- GET /api/events?status=   open (default) or recent alerts
- GET /api/events/{id}      one alert: evidence, history, airports and track
- GET /api/flights/{id}/track   recent live positions of one flight
- GET /api/coverage?hours=1     OpenSky x Wingbits per region
- GET /api/scope?hours=24       coverage grid: cells in scope and what each source saw
- GET /health               the app and the database answer
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from app.config import get_settings
from app.flows.verify import VERIFIED_SOURCES
from app.sources.factory import build_sources
from app.storage import repo
from app.storage.db import session_scope
from app.storage.tables import (
    AirportRow,
    CellFlightRow,
    CellHourRow,
    CycleRow,
    EventRow,
    FlightRow,
    PositionRow,
)

STATIC = Path(__file__).parent / "static"
LIVE_MINUTES = 10

app = FastAPI(title="Global Flight Disruption Monitor", docs_url="/api/docs")


def _iso(dt):
    dt = repo.utc(dt)
    return dt.isoformat() if dt else None


def _airport(session, icao: str | None) -> dict | None:
    if not icao:
        return None
    a = session.get(AirportRow, icao)
    if a is None:
        return {"icao": icao, "iata": None, "name": None, "lat": None, "lon": None}
    return {"icao": a.icao, "iata": a.iata, "name": a.name, "lat": a.latitude, "lon": a.longitude}


def _code(session, icao: str | None) -> str | None:
    """IATA on screen; ICAO only when the airport has no IATA code."""
    a = _airport(session, icao)
    return (a["iata"] or a["icao"]) if a else None


def _event_row(session, e: EventRow) -> dict:
    return {
        "id": e.id,
        "callsign": e.callsign,
        "flight_number": e.flight_number,
        "state": e.state,
        "kind": e.kind,
        "origin": _code(session, e.origin_icao),
        "planned": _code(session, e.planned_destination_icao),
        "airport": _code(session, e.airport_icao),
        "basis": e.basis,
        "confidence": round(e.confidence or 0, 2),
        "band": "high" if e.confidence >= 0.8 else "medium" if e.confidence >= 0.6 else "low",
        "opened_at": _iso(e.opened_at),
        "confirmed_at": _iso(e.confirmed_at),
        "landed_at": _iso(e.landed_at),
        "landed": _code(session, e.landed_icao),
        "closed_at": _iso(e.closed_at),
        "closure": e.closure,
        "last_data_at": _iso(e.last_data_at),
        "origin_ap": _airport(session, e.origin_icao),
        "planned_ap": _airport(session, e.planned_destination_icao),
        "candidate_ap": _airport(session, e.airport_icao),
    }


def _route_checks(session, since) -> dict:
    """Route checks (B11) summed over the cycles since ``since``."""
    total = {"routes_checked": 0, "routes_corrected": 0, "held": 0}
    for checks in session.scalars(
        select(CycleRow.route_checks).where(CycleRow.started_at >= since)
    ):
        for k, v in (checks or {}).items():
            total[k] = total.get(k, 0) + v
    return total


@app.get("/health")
def health():
    with session_scope() as s:
        s.execute(text("select 1"))
    return {"ok": True}


@app.get("/api/summary")
def summary():
    settings = get_settings()
    now = datetime.now(UTC)
    with session_scope() as s:
        last = s.scalar(select(CycleRow).order_by(CycleRow.started_at.desc()).limit(1))
        day_ago = now - timedelta(hours=24)
        cycles_24h = s.scalar(select(func.count()).select_from(CycleRow)
                              .where(CycleRow.started_at >= day_ago)) or 0  # fmt: skip
        flights_today = s.scalar(select(func.count()).select_from(FlightRow)
                                 .where(FlightRow.service_date == now.date())) or 0  # fmt: skip
        sources = build_sources(settings)
        budget = sources.budget
        repo.load_budget(s, budget)
        configured = set(sources.configured())
        spend = [
            {"source": name, **b, "configured": name in configured}
            for name, b in budget.snapshot().items()
            if name != "adsblol"  # not used by the cycle (routes come from the routes file)
        ]
        counts = repo.counts(s)
        return {
            "now": now.isoformat(),
            "airlines": settings.airlines,
            "interval_seconds": settings.opensky_interval_seconds,
            "last_cycle": None
            if last is None
            else {
                "started_at": _iso(last.started_at),
                "source": last.position_source,
                "aircraft": last.aircraft,
                "new_routes": last.new_routes,
                "confirmations": last.confirmations,
                "events_changed": last.events_changed,
                "errors": last.errors or {},
                "route_checks": last.route_checks or {},
            },
            "cycles_24h": cycles_24h,
            "route_checks_24h": _route_checks(s, day_ago),
            "flights_today": flights_today,
            "open_events": counts["open_events"],
            "spend": spend,
        }


@app.get("/api/live")
def live():
    since = datetime.now(UTC) - timedelta(minutes=LIVE_MINUTES)
    with session_scope() as s:
        latest = (
            select(PositionRow.flight_id, func.max(PositionRow.observed_at).label("t"))
            .where(PositionRow.observed_at >= since, PositionRow.source.not_like("%-path"))
            .group_by(PositionRow.flight_id)
            .subquery()
        )
        rows = s.execute(
            select(PositionRow, FlightRow)
            .join(
                latest,
                (PositionRow.flight_id == latest.c.flight_id)
                & (PositionRow.observed_at == latest.c.t),
            )  # fmt: skip
            .join(FlightRow, FlightRow.id == PositionRow.flight_id)
        ).all()
        events = {
            fid: (eid, state)
            for fid, eid, state in s.execute(
                select(EventRow.flight_id, EventRow.id, EventRow.state).where(
                    EventRow.state != "closed"
                )
            ).all()
        }
        out, seen = [], set()
        for p, f in rows:
            if f.id in seen:
                continue
            seen.add(f.id)
            out.append({
                "flight_id": f.id, "callsign": f.callsign, "flight_number": f.flight_number,
                "origin": _code(s, f.origin_icao), "destination": _code(s, f.destination_icao),
                "lat": p.latitude, "lon": p.longitude, "altitude_ft": p.altitude_ft,
                "speed_kt": p.ground_speed_kt, "heading": p.heading_deg, "on_ground": p.on_ground,
                "squawk": p.squawk, "at": _iso(p.observed_at),
                "vertical_rate_fpm": p.vertical_rate_fpm, "source": p.source,
                "airline_icao": f.airline_icao,
                "route_source": f.route_source,
                "route_verified": f.route_source in VERIFIED_SOURCES,
                "origin_ap": _airport(s, f.origin_icao),
                "destination_ap": _airport(s, f.destination_icao),
                "event": events.get(f.id, (None, None))[1],
                "event_id": events.get(f.id, (None, None))[0],
            })  # fmt: skip
        return out


@app.get("/api/events")
def events(status: str = "open"):
    with session_scope() as s:
        q = select(EventRow).order_by(EventRow.opened_at.desc()).limit(200)
        if status == "open":
            q = q.where(EventRow.state != "closed")
        elif status == "recent":
            q = q.where(EventRow.opened_at >= datetime.now(UTC) - timedelta(days=7))
        else:
            raise HTTPException(400, "status must be open or recent")
        return [_event_row(s, e) for e in s.scalars(q)]


@app.get("/api/events/{event_id}")
def event(event_id: int):
    with session_scope() as s:
        e = s.get(EventRow, event_id)
        if e is None:
            raise HTTPException(404, "no such alert")
        flight = s.get(FlightRow, e.flight_id)
        track = s.scalars(
            select(PositionRow)
            .where(PositionRow.flight_id == e.flight_id)
            .order_by(PositionRow.observed_at)
        )
        return {
            **_event_row(s, e),
            "registration_hex": flight.icao24 if flight else None,
            "airports": {
                "origin": _airport(s, e.origin_icao),
                "planned": _airport(s, e.planned_destination_icao),
                "candidate": _airport(s, e.airport_icao),
            },
            "evidence": e.evidence or [],
            "history": [{**h, "airport": _code(s, h.get("airport_icao"))} for h in e.history or []],
            "track": [
                {
                    "lat": p.latitude,
                    "lon": p.longitude,
                    "at": _iso(p.observed_at),
                    "alt": p.altitude_ft,
                    "source": p.source,
                    "on_ground": p.on_ground,
                }
                for p in track
            ],  # fmt: skip
        }


@app.get("/api/flights/{flight_id}/track")
def flight_track(flight_id: int, hours: int = 3):
    """Live positions of one flight in the last ``hours`` (for the map when it is clicked)."""
    since = datetime.now(UTC) - timedelta(hours=min(max(hours, 1), 24))
    with session_scope() as s:
        flight = s.get(FlightRow, flight_id)
        if flight is None:
            raise HTTPException(404, "no such flight")
        return [
            {"lat": p.latitude, "lon": p.longitude, "at": _iso(p.observed_at),
             "alt": p.altitude_ft, "on_ground": p.on_ground}
            for p in repo.recent_track(s, flight, since)
        ]  # fmt: skip


@app.get("/api/coverage")
def coverage_by_region(hours: int = 1):
    """OpenSky x Wingbits per region, averaged per query over the last ``hours`` (B12)."""
    since = datetime.now(UTC) - timedelta(hours=min(max(hours, 1), 168))
    keys = ("only_opensky", "only_wingbits", "both", "monitored_only_opensky",
            "monitored_only_wingbits", "monitored_both")  # fmt: skip
    medians = ("median_distance_nm", "median_gap_s", "median_altitude_diff_ft")
    acc: dict[str, dict] = {}
    requests = 0
    with session_scope() as s:
        for cov in s.scalars(select(CycleRow.coverage).where(CycleRow.started_at >= since)):
            if not cov:
                continue
            requests += cov.get("requests", 0)
            for region, st in (cov.get("by_region") or {}).items():
                blank = {"queries": 0, "callsign_differs": 0, **{k: 0 for k in keys}}
                a = acc.setdefault(region, {**blank, **{m: [] for m in medians}})
                a["queries"] += 1
                a["callsign_differs"] += st.get("callsign_differs", 0)
                for k in keys:
                    a[k] += st.get(k, 0)
                for m in medians:
                    if st.get(m) is not None:
                        a[m].append(st[m])
    order = ["Sul", "Sudeste", "Centro-Oeste", "Nordeste", "Norte"]
    out = []
    for region in sorted(acc, key=lambda r: order.index(r) if r in order else 99):
        a, n = acc[region], acc[region]["queries"]
        out.append({
            "region": region, "queries": n, "callsign_differs": a["callsign_differs"],
            **{k: round(a[k] / n, 1) for k in keys},
            **{m: round(sum(a[m]) / len(a[m]), 2) if a[m] else None for m in medians},
        })  # fmt: skip
    return {"hours": hours, "wingbits_requests": requests, "regions": out}


@app.get("/api/scope")
def coverage_scope(hours: int = 24):
    """B13: cells where the monitored airlines fly, with what OpenSky and Wingbits saw there."""
    from app.coverage import grid

    now = datetime.now(UTC)
    since = now - timedelta(hours=min(max(hours, 1), 336))
    with session_scope() as s:
        cells = repo.scope_cells(s)
        names = {a.icao: a.iata or a.icao for a in s.scalars(select(AirportRow))}
        hours_rows = s.execute(
            select(CellHourRow.cell, func.sum(CellHourRow.opensky_all),
                   func.sum(CellHourRow.opensky_low), func.sum(CellHourRow.lost),
                   func.sum(CellHourRow.lost_low), func.sum(CellHourRow.found),
                   func.count()).where(CellHourRow.hour >= since).group_by(CellHourRow.cell)
        ).all()  # fmt: skip
        by_hour = {r[0]: r[1:] for r in hours_rows}
        flights: dict[str, dict] = {}
        for r in s.scalars(select(CellFlightRow).where(CellFlightRow.day >= since.date())):
            f = flights.setdefault(
                r.cell, {"only_opensky": 0, "only_wingbits": 0, "both": 0, "low": 0}
            )
            f[
                "both"
                if r.opensky and r.wingbits
                else "only_opensky"
                if r.opensky
                else "only_wingbits"
            ] += 1
            f["low"] += r.low
        out = []
        for c in cells:
            lamin, lomin, lamax, lomax = grid.bounds(c.cell)
            h = by_hour.get(c.cell, (0, 0, 0, 0, 0, 0))
            n_hours = h[5] or 1
            out.append({
                "cell": c.cell, "bounds": [lamin, lomin, lamax, lomax], "reason": c.reason,
                "planned_routes": c.planned_routes, "observed_per_day": c.observed_per_day,
                "airports": [names.get(a, a) for a in c.airports.split(",") if a],
                "airlines": [a for a in c.airlines.split(",") if a],
                "opensky_per_snapshot": round((h[0] or 0) / (n_hours * 30), 1),
                "opensky_low_per_snapshot": round((h[1] or 0) / (n_hours * 30), 1),
                "lost": h[2] or 0, "lost_low": h[3] or 0, "found": h[4] or 0,
                "monitored_flights": flights.get(c.cell, {"only_opensky": 0, "only_wingbits": 0,
                                                          "both": 0, "low": 0}),
            })  # fmt: skip
        reasons = {}
        for c in cells:
            reasons[c.reason] = reasons.get(c.reason, 0) + 1
        return {"hours": hours, "cells": len(cells), "by_reason": reasons,
                "updated_at": _iso(max((c.updated_at for c in cells), default=None)),
                "scope": out}  # fmt: skip


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
