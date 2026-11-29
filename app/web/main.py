"""Dashboard: a small read-only API and one page.

    uvicorn app.web.main:app --port 8000      (docker-compose service "web")

Endpoints
- GET /api/summary          last cycle, counts, spending per source this period
- GET /api/live             latest position of each monitored flight (last 10 minutes)
- GET /api/events?status=   open (default) or recent alerts
- GET /api/events/{id}      one alert: evidence, history, airports and track
- GET /api/flights/{id}/track   recent live positions of one flight
- GET /api/scope?hours=24       coverage grid: cells in scope and what each source saw
- GET /api/crosscheck           daily crosscheck against FR24, one row per day
- GET /api/crosscheck/{day}     that day's diverted/returned flights, false alarms, coverage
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
    CrosscheckFlightRow,
    CrosscheckRunRow,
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


def _cell_status(row) -> dict:
    if row is None:
        return {"status": "unknown", "candidate": None, "streak": 0, "tests": 0,
                "last_test_at": None, "next_test_at": None, "last_result": None}  # fmt: skip
    return {"status": row.status, "candidate": row.candidate, "streak": row.streak,
            "tests": row.tests, "last_test_at": _iso(row.last_test_at),
            "next_test_at": _iso(row.next_test_at), "last_result": row.last_result}  # fmt: skip


@app.get("/api/scope")
def coverage_scope(hours: int = 24):
    """B13: cells where the monitored airlines fly, with what OpenSky and Wingbits saw there."""
    from app.coverage import grid

    now = datetime.now(UTC)
    since = now - timedelta(hours=min(max(hours, 1), 336))
    with session_scope() as s:
        cells = repo.scope_cells(s)
        statuses = repo.cell_statuses(s)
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
                **_cell_status(statuses.get(c.cell)),
            })  # fmt: skip
        reasons, by_status = {}, {}
        for c in out:
            reasons[c["reason"]] = reasons.get(c["reason"], 0) + 1
            by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        last = s.scalar(select(CycleRow).order_by(CycleRow.started_at.desc()).limit(1))
        day_ago = now - timedelta(hours=24)
        wb_requests = sum((cov or {}).get("requests", 0) for cov in s.scalars(
            select(CycleRow.coverage).where(CycleRow.started_at >= day_ago)))  # fmt: skip
        return {"hours": hours, "cells": len(cells), "by_reason": reasons,
                "by_status": by_status, "wingbits_requests_24h": wb_requests,
                "last_cycle": (last.coverage or {}) if last else {},
                "updated_at": _iso(max((c.updated_at for c in cells), default=None)),
                "scope": out}  # fmt: skip


@app.get("/api/crosscheck")
def crosscheck_runs(days: int = 30):
    """B15: one row per day and airline, newest first."""
    with session_scope() as s:
        rows = s.scalars(select(CrosscheckRunRow).order_by(CrosscheckRunRow.day.desc())
                         .limit(min(max(days, 1), 365))).all()  # fmt: skip
        return [{"day": r.day.isoformat(), "airline": r.airline, "ran_at": _iso(r.ran_at),
                 "flights": r.flights, "diverted": r.diverted, "returned": r.returned,
                 "detected": r.detected, "late": r.late, "missed": r.missed,
                 "false_alarms": r.false_alarms, "seen_flights": r.seen_flights,
                 "coverage_pct": r.coverage_pct, "credits": r.credits, "complete": r.complete,
                 "error": r.error} for r in rows]  # fmt: skip


@app.get("/api/crosscheck/{day}")
def crosscheck_day(day: str):
    """B15: the flights of one day that matter (diverted, returned, false alarms) and the
    coverage of every flight."""
    from datetime import date as _date

    try:
        d = _date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(400, "day must be YYYY-MM-DD") from exc
    with session_scope() as s:
        names = {a.icao: a.iata or a.icao for a in s.scalars(select(AirportRow))}
        rows = s.scalars(select(CrosscheckFlightRow).where(CrosscheckFlightRow.day == d)).all()
        if (
            not rows
            and s.scalars(select(CrosscheckRunRow).where(CrosscheckRunRow.day == d)).first() is None
        ):
            raise HTTPException(404, "no crosscheck for that day")
        code = lambda icao: names.get(icao, icao) if icao else None  # noqa: E731
        key = {"detected": 0, "late": 1, "missed": 2, "false_alarm": 3, "ok": 4}
        out = []
        for r in sorted(rows, key=lambda r: (key.get(r.outcome, 9), r.takeoff_at or datetime.min)):
            out.append({"fr24_id": r.fr24_id, "callsign": r.callsign, "flight": r.flight,
                        "origin": code(r.origin_icao), "planned": code(r.planned_icao),
                        "actual": code(r.actual_icao), "takeoff_at": _iso(r.takeoff_at),
                        "landed_at": _iso(r.landed_at), "category": r.category,
                        "outcome": r.outcome, "event_id": r.event_id,
                        "event_state": r.event_state, "event_airport": code(r.event_airport),
                        "opened_at": _iso(r.opened_at), "confirmed_at": _iso(r.confirmed_at),
                        "lead_minutes": r.lead_minutes, "airport_right": r.airport_right,
                        "opensky_points": r.opensky_points, "wingbits_points": r.wingbits_points,
                        "coverage_pct": r.coverage_pct})  # fmt: skip
        buckets = {"0": 0, "1-49": 0, "50-89": 0, "90-100": 0}
        for r in rows:
            c = r.coverage_pct or 0
            buckets["0" if c == 0 else "1-49" if c < 50 else "50-89" if c < 90 else "90-100"] += 1
        return {"day": day, "coverage_buckets": buckets,
                "flights": [f for f in out if f["outcome"] != "ok"],
                "ok_flights": sum(f["outcome"] == "ok" for f in out)}  # fmt: skip


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
