"""Dashboard: a small read-only API and one page.

    uvicorn app.web.main:app --port 8000      (docker compose service "web")

Endpoints
- GET /api/summary            jobs' last runs, counts, spending per source this period
- GET /api/live               latest position of each flight seen in the last 20 minutes
- GET /api/events?status=     open (default) or recent alerts
- GET /api/events/{id}        one alert: evidence, history, airports and track
- GET /api/flights/{id}/track positions of one flight in the last hours
- GET /api/watches?hours=24   flights put on the 2-minute watch, and why
- GET /api/coverage?hours=24  per snapshot: flights expected in the air vs seen; per route
- GET /api/closure            daily closure, one row per day
- GET /api/closure/{day}      that day's diverted/returned flights, false alarms, settling
- GET /api/report?days=7      one Markdown file of everything above, to download (B28)
- GET /health                 the app and the database answer
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from app import report
from app.config import get_settings
from app.pipeline import coverage, expected
from app.sources.factory import build_sources
from app.storage import repo
from app.storage.db import session_scope
from app.storage.tables import (
    AirportRow,
    ClosureDayRow,
    ClosureFlightRow,
    EventRow,
    FlightRow,
    PositionRow,
    RunRow,
    WatchRow,
)

STATIC = Path(__file__).parent / "static"
LIVE_MINUTES = 20  # a snapshot every 15 minutes, plus margin
JOBS = ("listing", "snapshot", "watch", "closure")

app = FastAPI(title="Global Flight Disruption Monitor", docs_url="/api/docs")


def _iso(dt):
    dt = repo.utc(dt)
    return dt.isoformat() if dt else None


class Airports:
    """Airport lookups for one request (IATA on screen, ICAO when there is no IATA)."""

    def __init__(self, session):
        self.rows = {a.icao: a for a in session.scalars(select(AirportRow))}

    def full(self, icao: str | None) -> dict | None:
        if not icao:
            return None
        a = self.rows.get(icao)
        if a is None:
            return {"icao": icao, "iata": None, "name": None, "lat": None, "lon": None}
        return {"icao": a.icao, "iata": a.iata, "name": a.name, "lat": a.latitude,
                "lon": a.longitude}  # fmt: skip

    def code(self, icao: str | None) -> str | None:
        if not icao:
            return None
        a = self.rows.get(icao)
        return (a.iata or a.icao) if a else icao


def _event_row(aps: Airports, e: EventRow) -> dict:
    return {
        "id": e.id, "flight_id": e.flight_id, "callsign": e.callsign,
        "flight_number": e.flight_number, "state": e.state, "kind": e.kind,
        "origin": aps.code(e.origin_icao), "planned": aps.code(e.planned_destination_icao),
        "airport": aps.code(e.airport_icao), "basis": e.basis,
        "confidence": round(e.confidence or 0, 2),
        "band": "high" if e.confidence >= 0.8 else "medium" if e.confidence >= 0.6 else "low",
        "opened_at": _iso(e.opened_at), "confirmed_at": _iso(e.confirmed_at),
        "landed_at": _iso(e.landed_at), "landed": aps.code(e.landed_icao),
        "closed_at": _iso(e.closed_at), "closure": e.closure,
        "last_data_at": _iso(e.last_data_at),
        "origin_ap": aps.full(e.origin_icao), "planned_ap": aps.full(e.planned_destination_icao),
        "candidate_ap": aps.full(e.airport_icao),
    }  # fmt: skip


def _run(r: RunRow | None) -> dict | None:
    if r is None:
        return None
    return {"started_at": _iso(r.started_at), "ok": r.ok, "stats": r.stats or {},
            "spent": r.spent or {}, "errors": r.errors or {}}  # fmt: skip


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
        runs = {job: _run(repo.last_run(s, job)) for job in JOBS}
        sources = build_sources(settings)
        repo.load_budget(s, sources.budget)
        configured = set(sources.configured())
        airborne = s.scalar(
            select(func.count(func.distinct(PositionRow.flight_id))).where(
                PositionRow.observed_at >= now - timedelta(minutes=LIVE_MINUTES),
                PositionRow.kind.in_(repo.LIVE_KINDS), PositionRow.on_ground.is_(False))
        ) or 0  # fmt: skip
        return {
            "now": now.isoformat(),
            "airlines": settings.airlines,
            "every_minutes": {"listing": settings.listing_every_minutes,
                              "snapshot": settings.snapshot_every_minutes,
                              "watch": settings.watch_every_minutes, "closure": 60},
            "runs": runs,
            "airborne": airborne,
            "watched": len(repo.active_watches(s)),
            "open_events": len(repo.open_event_flights(s)),
            "listed_today": s.scalar(select(func.count()).select_from(FlightRow)
                                     .where(FlightRow.service_date == now.date())) or 0,
            "spend": [{"source": name, **b, "configured": name in configured}
                      for name, b in sources.budget.snapshot().items()],
        }  # fmt: skip


@app.get("/api/live")
def live():
    since = datetime.now(UTC) - timedelta(minutes=LIVE_MINUTES)
    with session_scope() as s:
        aps = Airports(s)
        latest = (
            select(PositionRow.flight_id, func.max(PositionRow.observed_at).label("t"))
            .where(PositionRow.observed_at >= since, PositionRow.kind.in_(repo.LIVE_KINDS))
            .group_by(PositionRow.flight_id)
            .subquery()
        )
        rows = s.execute(
            select(PositionRow, FlightRow)
            .join(latest, (PositionRow.flight_id == latest.c.flight_id)
                  & (PositionRow.observed_at == latest.c.t))
            .join(FlightRow, FlightRow.id == PositionRow.flight_id)
        ).all()  # fmt: skip
        events = {fid: (eid, state) for fid, eid, state in s.execute(
            select(EventRow.flight_id, EventRow.id, EventRow.state)
            .where(EventRow.state != "closed"))}  # fmt: skip
        watched = {w.flight_id: w for w in repo.active_watches(s)}
        out, seen = [], set()
        for p, f in rows:
            if f.id in seen:
                continue
            seen.add(f.id)
            w = watched.get(f.id)
            out.append({
                "flight_id": f.id, "callsign": f.callsign, "flight_number": f.flight_number,
                "registration": f.registration, "aircraft_type": f.aircraft_type,
                "origin": aps.code(f.origin_icao), "destination": aps.code(f.destination_icao),
                "lat": p.latitude, "lon": p.longitude, "altitude_ft": p.altitude_ft,
                "speed_kt": p.ground_speed_kt, "heading": p.heading_deg, "on_ground": p.on_ground,
                "squawk": p.squawk, "at": _iso(p.observed_at),
                "vertical_rate_fpm": p.vertical_rate_fpm, "kind": p.kind,
                "origin_ap": aps.full(f.origin_icao),
                "destination_ap": aps.full(f.destination_icao),
                "watch": {"reason": w.reason, "detail": w.detail,
                          "since": _iso(w.started_at)} if w else None,
                "event": events.get(f.id, (None, None))[1],
                "event_id": events.get(f.id, (None, None))[0],
            })  # fmt: skip
        return out


@app.get("/api/events")
def events(status: str = "open"):
    with session_scope() as s:
        aps = Airports(s)
        q = select(EventRow).order_by(EventRow.opened_at.desc()).limit(200)
        if status == "open":
            q = q.where(EventRow.state != "closed")
        elif status == "recent":
            q = q.where(EventRow.opened_at >= datetime.now(UTC) - timedelta(days=7))
        else:
            raise HTTPException(400, "status must be open or recent")
        return [_event_row(aps, e) for e in s.scalars(q)]


def _points(rows) -> list[dict]:
    return [{"lat": p.latitude, "lon": p.longitude, "at": _iso(p.observed_at),
             "alt": p.altitude_ft, "kind": p.kind, "on_ground": p.on_ground}
            for p in rows]  # fmt: skip


@app.get("/api/events/{event_id}")
def event(event_id: int):
    with session_scope() as s:
        e = s.get(EventRow, event_id)
        if e is None:
            raise HTTPException(404, "no such alert")
        aps = Airports(s)
        flight = s.get(FlightRow, e.flight_id)
        rows = s.scalars(select(PositionRow).where(PositionRow.flight_id == e.flight_id)
                         .order_by(PositionRow.observed_at))  # fmt: skip
        return {
            **_event_row(aps, e),
            "registration": flight.registration if flight else None,
            "icao24": flight.icao24 if flight else None,
            "airports": {"origin": aps.full(e.origin_icao),
                         "planned": aps.full(e.planned_destination_icao),
                         "candidate": aps.full(e.airport_icao)},
            "evidence": e.evidence or [],
            "history": [{**h, "airport": aps.code(h.get("airport_icao"))}
                        for h in e.history or []],
            "track": _points(rows),
        }  # fmt: skip


@app.get("/api/flights/{flight_id}/track")
def flight_track(flight_id: int, hours: int = 6):
    since = datetime.now(UTC) - timedelta(hours=min(max(hours, 1), 24))
    with session_scope() as s:
        if s.get(FlightRow, flight_id) is None:
            raise HTTPException(404, "no such flight")
        rows = s.scalars(select(PositionRow).where(PositionRow.flight_id == flight_id,
                                                   PositionRow.observed_at >= since)
                         .order_by(PositionRow.observed_at))  # fmt: skip
        return _points(rows)


@app.get("/api/watches")
def watches(hours: int = 24):
    since = datetime.now(UTC) - timedelta(hours=min(max(hours, 1), 168))
    with session_scope() as s:
        aps = Airports(s)
        rows = s.execute(
            select(WatchRow, FlightRow).join(FlightRow, FlightRow.id == WatchRow.flight_id)
            .where((WatchRow.ended_at.is_(None)) | (WatchRow.started_at >= since))
            .order_by(WatchRow.started_at.desc()).limit(300)
        ).all()  # fmt: skip
        return [{"flight_id": f.id, "flight": f.flight_number or f.callsign,
                 "origin": aps.code(f.origin_icao), "destination": aps.code(f.destination_icao),
                 "reason": w.reason, "detail": w.detail, "started_at": _iso(w.started_at),
                 "ended_at": _iso(w.ended_at), "end_reason": w.end_reason}
                for w, f in rows]  # fmt: skip


@app.get("/api/coverage")
def coverage_view(hours: int = 24):
    """How much of the listed flights Wingbits saw: per snapshot and per route."""
    now = datetime.now(UTC)
    since = now - timedelta(hours=min(max(hours, 1), 168))
    with session_scope() as s:
        aps = Airports(s)
        airports = repo.airports(s)
        series = []
        for r in repo.snapshot_runs(s, since, now):
            st = r.stats or {}
            series.append({"at": _iso(r.started_at), "expected": st.get("expected_airborne", 0),
                           "seen": st.get("seen_airborne", 0),
                           "unlisted": st.get("unlisted_count", 0),
                           "requests": st.get("requests", 0)})  # fmt: skip
        flights = [f for f in s.scalars(select(FlightRow).where(
            FlightRow.first_seen >= since - timedelta(hours=6)))
            if expected.airborne(f, airports)[0] >= since
            and expected.airborne(f, airports)[1] <= now]  # fmt: skip
        cover = coverage.by_flight(s, airports, flights)
        routes: dict[tuple, dict] = {}
        for f in flights:
            snaps, seen = cover.get(f.id, (0, 0))
            if not snaps:
                continue
            r = routes.setdefault((f.origin_icao, f.destination_icao), {
                "origin": aps.full(f.origin_icao), "destination": aps.full(f.destination_icao),
                "flights": 0, "snapshots": 0, "seen": 0, "never_seen": 0})  # fmt: skip
            r["flights"] += 1
            r["snapshots"] += snaps
            r["seen"] += seen
            r["never_seen"] += seen == 0
        out = sorted(routes.values(), key=lambda r: r["seen"] / r["snapshots"])
        for r in out:
            r["pct"] = coverage.pct(r["snapshots"], r["seen"])
        total_snaps = sum(r["snapshots"] for r in out)
        total_seen = sum(r["seen"] for r in out)
        return {"hours": hours, "series": series, "routes": out,
                "flights": sum(r["flights"] for r in out),
                "never_seen": sum(r["never_seen"] for r in out),
                "pct": coverage.pct(total_snaps, total_seen)}  # fmt: skip


@app.get("/api/closure")
def closure_days(days: int = 30):
    with session_scope() as s:
        rows = s.scalars(select(ClosureDayRow).order_by(ClosureDayRow.day.desc())
                         .limit(min(max(days, 1), 365))).all()  # fmt: skip
        return [{"day": r.day.isoformat(), "airline": r.airline, "ran_at": _iso(r.ran_at),
                 "flights": r.flights, "settled_free": r.settled_free, "checked": r.checked,
                 "unsettled": r.unsettled, "diverted": r.diverted, "returned": r.returned,
                 "detected": r.detected, "late": r.late, "missed": r.missed,
                 "false_alarms": r.false_alarms, "coverage_pct": r.coverage_pct,
                 "credits": r.credits, "complete": r.complete, "error": r.error}
                for r in rows]  # fmt: skip


@app.get("/api/closure/{day}")
def closure_day(day: str):
    try:
        d = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(400, "day must be YYYY-MM-DD") from exc
    with session_scope() as s:
        aps = Airports(s)
        rows = s.execute(
            select(ClosureFlightRow, FlightRow)
            .join(FlightRow, FlightRow.id == ClosureFlightRow.flight_id)
            .where(ClosureFlightRow.day == d)
        ).all()
        if not rows and not s.scalars(select(ClosureDayRow).where(ClosureDayRow.day == d)).first():
            raise HTTPException(404, "that day is not closed")
        events = {e.id: e for e in s.scalars(select(EventRow).where(
            EventRow.id.in_([c.event_id for c, _ in rows if c.event_id])))}  # fmt: skip
        order = {"detected": 0, "late": 1, "missed": 2, "false_alarm": 3, "unknown": 4, "ok": 5}
        out, settled, buckets = [], {}, {"0": 0, "1-49": 0, "50-89": 0, "90-100": 0}
        for c, f in rows:
            settled[c.settled_by] = settled.get(c.settled_by, 0) + 1
            pct = c.coverage_pct or 0
            buckets["0" if pct == 0 else "1-49" if pct < 50 else "50-89" if pct < 90
                    else "90-100"] += 1  # fmt: skip
            if c.outcome == "ok":
                continue
            e = events.get(c.event_id)
            out.append({
                "flight_id": f.id, "flight": f.flight_number or f.callsign, "callsign": f.callsign,
                "registration": f.registration, "origin": aps.code(f.origin_icao),
                "planned": aps.code(f.destination_icao), "actual": aps.code(c.actual_icao),
                "next_origin": aps.code(c.next_origin_icao), "chain": c.chain,
                "settled_by": c.settled_by, "landed_at": _iso(f.landed_at),
                "category": c.category, "outcome": c.outcome, "event_id": c.event_id,
                "event_airport": aps.code(e.airport_icao) if e else None,
                "opened_at": _iso(e.opened_at) if e else None, "lead_minutes": c.lead_minutes,
                "airport_right": c.airport_right, "coverage_pct": c.coverage_pct,
            })  # fmt: skip
        out.sort(key=lambda x: (order.get(x["outcome"], 9), x["flight"] or ""))
        return {"day": day, "settled_by": settled, "coverage_buckets": buckets, "flights": out,
                "ok_flights": sum(c.outcome == "ok" for c, _ in rows)}  # fmt: skip


@app.get("/api/report")
def report_file(days: int = 7):
    """The Markdown report (database only), as a file to download and send."""
    now = datetime.now(UTC)
    with session_scope() as s:
        body = report.build(s, days, now)
    name = f"gfdm-report-{now:%Y-%m-%d-%H%M}Z.md"
    return PlainTextResponse(
        body,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
