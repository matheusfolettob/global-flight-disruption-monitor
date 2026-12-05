"""One Markdown report of how the monitor is doing, to read or send to someone (B28).

    GET /api/report?days=7                        (dashboard button "Report")
    python -m app.report --days 7 > report.md     (scripts/report.sh)

Reads only the database: no API is called and no key is shown. Sections:

1. Jobs: runs, failures, duration, gaps against the cadence
2. Spend: per day, source and job, against the estimates and caps
3. The FR24 list: flights per day and aircraft seen flying outside it
4. Wingbits coverage: per day, per route, per flight
5. Landing check: what FR24 answered and how good the free guess was (B26)
6. Watches and clues: which clues led to real disruptions and which were noise
7. Closure and accuracy: detected / late / missed / false alarms, lead time, airport
8. Free settling checked against FR24 (chain or arrival vs FR24's own answer)
9. Every disruption and every false alarm, with the alert's reasons
10. Every alert of the period
11. Errors
"""

import argparse
import statistics
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.pipeline import coverage
from app.storage import repo
from app.storage.tables import (
    AirportRow,
    ClosureDayRow,
    ClosureFlightRow,
    EventRow,
    FlightRow,
    RunRow,
    SourceUsageRow,
    WatchRow,
)

JOBS = ("listing", "snapshot", "watch", "closure")
ESTIMATE_PER_DAY = {"fr24": 1400, "wingbits": 470}  # docs: CLAUDE.md, B26
ABNORMAL = ("diverted", "returned")


def _t(dt: datetime | None) -> str:
    dt = repo.utc(dt)
    return dt.strftime("%m-%d %H:%MZ") if dt else "–"


def _pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "–"


def _num(x) -> str:
    if x is None:
        return "–"
    if isinstance(x, float):
        return f"{x:,.1f}" if x != int(x) else f"{int(x):,}"
    return f"{x:,}" if isinstance(x, int) else str(x)


def _median(values: list[float]) -> str:
    return f"{statistics.median(values):.1f}" if values else "–"


def _table(header: list[str], rows: list[list]) -> list[str]:
    if not rows:
        return ["_(none)_", ""]
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        cells = [_num(c) if not isinstance(c, str) else c for c in r]
        out.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    return [*out, ""]


class _Codes:
    def __init__(self, session: Session):
        self.rows = {a.icao: (a.iata or a.icao) for a in session.scalars(select(AirportRow))}

    def __call__(self, icao: str | None) -> str:
        return self.rows.get(icao, icao) if icao else "–"


def build(session: Session, days: int = 7, now: datetime | None = None) -> str:
    settings = get_settings()
    now = now or datetime.now(UTC)
    days = min(max(days, 1), 30)
    since = datetime.combine(now.date() - timedelta(days=days - 1), datetime.min.time(), UTC)
    code = _Codes(session)
    day_list = [since.date() + timedelta(days=i) for i in range(days)]

    runs = list(session.scalars(select(RunRow).where(RunRow.started_at >= since)
                                .order_by(RunRow.started_at)))  # fmt: skip
    flights = list(session.scalars(select(FlightRow).where(FlightRow.service_date >= since.date())))
    fl_by_id = {f.id: f for f in flights}
    events = list(session.scalars(select(EventRow).where(EventRow.opened_at >= since)
                                  .order_by(EventRow.opened_at)))  # fmt: skip
    watches = list(session.scalars(select(WatchRow).where(WatchRow.started_at >= since)))
    closure_days = list(session.scalars(select(ClosureDayRow).where(
        ClosureDayRow.day >= since.date()).order_by(ClosureDayRow.day)))  # fmt: skip
    closure_rows = list(session.scalars(select(ClosureFlightRow).where(
        ClosureFlightRow.day >= since.date())))  # fmt: skip
    for c in closure_rows:  # closed flights may predate the window's listed flights
        if c.flight_id not in fl_by_id:
            fl_by_id[c.flight_id] = session.get(FlightRow, c.flight_id)
    ev_by_flight = {e.flight_id: e for e in events}
    for c in closure_rows:
        if c.event_id and c.flight_id not in ev_by_flight:
            ev_by_flight[c.flight_id] = session.get(EventRow, c.event_id)

    L: list[str] = [
        "# GFDM report",
        "",
        f"- Generated: {now:%Y-%m-%d %H:%M} UTC · window: {since:%Y-%m-%d} → {now:%Y-%m-%d} "
        f"({days} UTC days, today partial)",
        f"- Airlines: {', '.join(settings.airlines)} · listing every "
        f"{settings.listing_every_minutes} min · snapshot {settings.snapshot_every_minutes} min · "
        f"watch {settings.watch_every_minutes} min · closure after {settings.closure_hour_utc}:00Z",
        f"- FR24 landing check: `{settings.fr24_landing_check}` · FR24 daily cap "
        f"{settings.fr24_daily_credit_cap:,} · Wingbits "
        f"{settings.wingbits_monthly_requests:,}/month",
        f"- Rows read: {len(runs):,} runs, {len(flights):,} flights, {len(events)} alerts, "
        f"{len(watches)} watches, {len(closure_days)} closed days",
        "",
    ]

    # 1. Jobs ---------------------------------------------------------------------------
    L += ["## 1. Jobs", ""]
    every = {"listing": settings.listing_every_minutes, "snapshot": settings.snapshot_every_minutes,
             "watch": settings.watch_every_minutes, "closure": 24 * 60}  # fmt: skip
    rows = []
    for job in JOBS:
        rs = [r for r in runs if r.job == job]
        durs = [(repo.utc(r.finished_at) - repo.utc(r.started_at)).total_seconds()
                for r in rs if r.finished_at]  # fmt: skip
        starts = [repo.utc(r.started_at) for r in rs]
        gaps = [(b - a).total_seconds() / 60 for a, b in zip(starts, starts[1:], strict=False)]
        late_gaps = [g for g in gaps if g > every[job] * 2]
        rows.append([job, len(rs), sum(not r.ok for r in rs), _t(starts[-1] if starts else None),
                     _median(durs), f"{max(durs):.0f}" if durs else "–",
                     f"{max(gaps):.0f}" if gaps else "–", len(late_gaps)])  # fmt: skip
    L += _table(["job", "runs", "failed", "last", "median s", "max s", "longest gap min",
                 "gaps > 2× cadence"], rows)  # fmt: skip
    outages = []
    snaps = [repo.utc(r.started_at) for r in runs if r.job == "snapshot"]
    for a, b in zip(snaps, snaps[1:], strict=False):
        if (b - a) > timedelta(minutes=settings.snapshot_every_minutes * 3):
            outages.append([_t(a), _t(b), f"{(b - a).total_seconds() / 60:.0f}"])
    if outages:
        L += ["Snapshot gaps longer than 3 cadences (worker down or stuck):", ""]
        L += _table(["from", "to", "min"], outages[:20])

    # 2. Spend --------------------------------------------------------------------------
    L += ["## 2. Spend", ""]
    per_day: dict[date, Counter] = defaultdict(Counter)
    per_job: dict[str, Counter] = defaultdict(Counter)
    for r in runs:
        d = repo.utc(r.started_at).date()
        for src, v in (r.spent or {}).items():
            per_day[d][src] += v or 0
            per_job[r.job][src] += v or 0
    rows = [[d.isoformat(), per_day[d]["fr24"], per_day[d]["wingbits"]] for d in day_list]
    L += _table(["day", "FR24 credits", "Wingbits requests"], rows)
    full = [d for d in day_list if d != now.date() and per_day[d]]
    for src in ("fr24", "wingbits"):
        if full:
            avg = sum(per_day[d][src] for d in full) / len(full)
            L.append(f"- {src}: {avg:,.0f}/day on full days (estimate {ESTIMATE_PER_DAY[src]:,}),"
                     f" ≈ {avg * 30:,.0f}/month")  # fmt: skip
    L.append("")
    rows = [[job, per_job[job]["fr24"], per_job[job]["wingbits"]] for job in JOBS]
    L += ["Per job, whole window:", ""] + _table(["job", "FR24", "Wingbits"], rows)
    usage = session.scalars(select(SourceUsageRow).order_by(SourceUsageRow.period_key.desc()))
    seen_src, rows = set(), []
    for u in usage:
        if u.source in seen_src:
            continue
        seen_src.add(u.source)
        rows.append([u.source, u.period_key, f"{u.used:,.0f}", f"{u.limit:,.0f}",
                     _pct(u.used, u.limit), _t(u.updated_at)])  # fmt: skip
    L += ["Current period (source_usage):", ""]
    L += _table(["source", "period", "used", "limit", "%", "updated"], rows)

    # 3. FR24 list ----------------------------------------------------------------------
    L += ["## 3. The FR24 list", ""]
    rows = []
    for d in day_list:
        fs = [f for f in flights if f.service_date == d]
        ss = [r.stats or {} for r in runs if r.job == "snapshot"
              and repo.utc(r.started_at).date() == d]  # fmt: skip
        rows.append([
            d.isoformat(), len(fs), sum(f.registration is None for f in fs),
            sum(f.destination_icao is None for f in fs), sum(f.landed_at is not None for f in fs),
            sum(f.actual_destination_icao not in (None, f.destination_icao) for f in fs),
            sum(s.get("unlisted_count", 0) for s in ss),
            max((s.get("unlisted_count", 0) for s in ss), default=0),
            sum(s.get("unlisted_looked_up", 0) for s in ss),
            sum(s.get("unlisted_added", 0) for s in ss),
        ])  # fmt: skip
    L += _table(["day", "flights", "no reg", "no dest", "FR24 landed", "FR24 dest ≠ planned",
                 "unlisted sightings", "max/snapshot", "looked up", "added"], rows)  # fmt: skip
    names = Counter()
    for r in runs:
        if r.job == "snapshot":
            names.update((r.stats or {}).get("unlisted", []))
    if names:
        L += ["Most frequent unlisted callsigns: "
              + ", ".join(f"{n} ({c})" for n, c in names.most_common(15)), ""]  # fmt: skip

    # 4. Coverage -----------------------------------------------------------------------
    L += ["## 4. Wingbits coverage", ""]
    rows = []
    for d in day_list:
        ss = [r.stats or {} for r in runs if r.job == "snapshot" and r.ok
              and repo.utc(r.started_at).date() == d]  # fmt: skip
        exp = sum(s.get("expected_airborne", 0) for s in ss)
        seen = sum(s.get("seen_airborne", 0) for s in ss)
        rows.append([d.isoformat(), len(ss), exp, seen, _pct(seen, exp),
                     sum(s.get("requests", 0) for s in ss),
                     _median([s.get("cells", 0) for s in ss])])  # fmt: skip
    L += ["Per snapshot (flights expected in the air vs seen):", ""]
    L += _table(["day", "snapshots", "expected", "seen", "%", "requests", "median cells"], rows)
    if closure_rows:
        buckets = Counter()
        routes: dict[tuple, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
        for c in closure_rows:
            p = c.coverage_pct
            buckets["no snapshot" if p is None else "0" if p == 0 else "1-49" if p < 50
                    else "50-89" if p < 90 else "90-100"] += 1  # fmt: skip
            f = fl_by_id.get(c.flight_id)
            if f is None or not c.snapshots:
                continue
            r = routes[(f.origin_icao, f.destination_icao)]
            r[0] += 1
            r[1] += c.snapshots
            r[2] += c.seen
            r[3] += c.seen == 0
        L += ["Closed flights by coverage % (snapshots in which Wingbits saw them):", ""]
        L += _table(
            ["0", "1-49", "50-89", "90-100", "no snapshot"],
            [[buckets[k] for k in ("0", "1-49", "50-89", "90-100", "no snapshot")]],
        )
        worst = sorted(routes.items(), key=lambda kv: (kv[1][2] / kv[1][1], -kv[1][0]))[:20]
        L += ["Worst routes (closed days):", ""]
        L += _table(["route", "flights", "snapshots", "seen", "%", "never seen"],
                    [[f"{code(o)}-{code(d)}", v[0], v[1], v[2],
                      _num(coverage.pct(v[1], v[2])), v[3]] for (o, d), v in worst])  # fmt: skip

    # 5. Landing check ------------------------------------------------------------------
    L += ["## 5. Landing check (B26)", ""]
    lc = Counter()
    for r in runs:
        if r.job == "snapshot":
            lc.update((r.stats or {}).get("landing_check", {}) or {})
    if lc:
        L += _table(["asked", "landed planned", "landed elsewhere", "diverting", "still flying",
                     "ended no landing", "landed unknown", "no answer"],
                    [[lc["asked"], lc["landed_planned"], lc["landed_elsewhere"], lc["diverting"],
                      lc["still_flying"], lc["ended_no_landing"], lc["landed_unknown"],
                      lc["no_answer"]]])  # fmt: skip
        L.append(f"- Free guess \"last seen low near the destination = landed there\": "
                 f"{lc['guess_landed']} guesses, {lc['guess_right']} right "
                 f"({_pct(lc['guess_right'], lc['guess_landed'])}); skipped by `unclear`: "
                 f"{lc['guessed_free']}")  # fmt: skip
        L.append("")
    else:
        L += ["_(no landing check in the window)_", ""]

    # 6. Watches and clues --------------------------------------------------------------
    L += ["## 6. Watches and clues", ""]
    clue_counts = Counter()
    for r in runs:
        if r.job == "snapshot":
            clue_counts.update((r.stats or {}).get("clues", {}) or {})
    closure_by_flight = {c.flight_id: c for c in closure_rows}
    by_reason: dict[str, Counter] = defaultdict(Counter)
    for w in watches:
        b = by_reason[w.reason]
        b["opened"] += 1
        b[f"end:{w.end_reason or 'open'}"] += 1
        if w.flight_id in ev_by_flight:
            b["alert"] += 1
        c = closure_by_flight.get(w.flight_id)
        if c is not None:
            b["closed"] += 1
            b["abnormal"] += c.category in ABNORMAL
    ends = sorted({k for b in by_reason.values() for k in b if k.startswith("end:")})
    rows = [
        [
            reason,
            clue_counts.get(reason, 0),
            b["opened"],
            b["alert"],
            b["closed"],
            b["abnormal"],
            _pct(b["abnormal"], b["closed"]),
            *[b[e] for e in ends],
        ]
        for reason, b in sorted(by_reason.items(), key=lambda kv: -kv[1]["opened"])
    ]
    L += _table(["clue", "times seen", "watches", "→ alert", "closed", "really disrupted",
                 "precision", *[e[4:] for e in ends]], rows)  # fmt: skip
    extra = {k: v for k, v in clue_counts.items() if k not in by_reason}
    if extra:
        L += [
            "Clues seen without opening a watch: "
            + ", ".join(f"{k} {v}" for k, v in extra.items()),
            "",
        ]

    # 7. Closure and accuracy -----------------------------------------------------------
    L += ["## 7. Closure and accuracy", ""]
    L += _table(["day", "flights", "free", "FR24", "unsettled", "diverted", "returned",
                 "detected", "late", "missed", "false alarms", "coverage %", "credits", "complete"],
                [[d.day.isoformat(), d.flights, d.settled_free, d.checked, d.unsettled,
                  d.diverted, d.returned, d.detected, d.late, d.missed, d.false_alarms,
                  _num(d.coverage_pct), d.credits, "yes" if d.complete else f"no: {d.error}"]
                 for d in closure_days])  # fmt: skip
    if closure_rows:
        ab = [c for c in closure_rows if c.category in ABNORMAL]
        out = Counter(c.outcome for c in closure_rows)
        caught = [c for c in ab if c.outcome == "detected"]
        leads = [c.lead_minutes for c in caught if c.lead_minutes is not None]
        rights = [c.airport_right for c in ab if c.airport_right is not None]
        alerts_normal = [c for c in closure_rows if c.category == "normal" and c.event_id]
        L += [
            f"- Disruptions (diverted + returned): **{len(ab)}** · detected before landing "
            f"**{len(caught)}** ({_pct(len(caught), len(ab))}) · late {out['late']} · "
            f"missed {out['missed']}",
            f"- Lead time before landing (detected): median {_median(leads)} min, "
            f"min {min(leads):.0f}, max {max(leads):.0f}"
            if leads
            else "- Lead time: –",
            f"- Airport right when the alert named one: {sum(rights)}/{len(rights)}",
            f"- Alerts on normal flights: {len(alerts_normal)} · counted as false alarms "
            f"{out['false_alarm']} (holding-only alerts are ok)",
            f"- Missed disruptions with zero coverage: "
            f"{sum(c.outcome == 'missed' and not c.seen for c in ab)} of {out['missed']}",
            f"- Unknown (could not settle): {out['unknown']} of {len(closure_rows)}",
            "",
        ]
        settled = Counter((c.settled_by, c.chain) for c in closure_rows)
        L += ["How flights were settled:", ""]
        L += _table(
            ["settled by", "chain", "flights"], [[a, b, n] for (a, b), n in settled.most_common()]
        )

    # 8. Free settling vs FR24 ----------------------------------------------------------
    L += ["## 8. Free settling checked against FR24", ""]
    L += ["Flights the closure settled for free (chain or arrival) that FR24 also answered "
          "(landing check or confirmation): do they agree?", ""]  # fmt: skip
    agree, disagree = 0, []
    for c in closure_rows:
        f = fl_by_id.get(c.flight_id)
        if c.settled_by not in ("chain", "arrival") or f is None or not f.actual_destination_icao:
            continue
        if f.actual_destination_icao == c.actual_icao:
            agree += 1
        else:
            disagree.append([c.day.isoformat(), f.flight_number or f.callsign or "–",
                             f.registration or "–", f"{code(f.origin_icao)}-"
                             f"{code(f.destination_icao)}", c.settled_by, c.chain,
                             code(c.actual_icao), code(f.actual_destination_icao)])  # fmt: skip
    L.append(
        f"- Agree: {agree} · disagree: {len(disagree)} "
        f"({_pct(len(disagree), agree + len(disagree))})"
    )
    L.append("")
    if disagree:
        L += _table(["day", "flight", "reg", "route", "settled by", "chain", "we said",
                     "FR24 said"], disagree[:40])  # fmt: skip

    # 9. Disruptions and false alarms in detail -----------------------------------------
    L += ["## 9. Every disruption and false alarm", ""]
    detail = [c for c in closure_rows if c.category in ABNORMAL or c.outcome == "false_alarm"]
    detail.sort(key=lambda c: (c.day, c.outcome))
    if not detail:
        L += ["_(none)_", ""]
    for c in detail:
        f = fl_by_id.get(c.flight_id)
        e = ev_by_flight.get(c.flight_id)
        if f is None:
            continue
        L.append(f"### {c.day} · {f.flight_number or f.callsign} ({f.registration or '–'}) "
                 f"{code(f.origin_icao)}→{code(f.destination_icao)} · {c.category} · "
                 f"**{c.outcome}**")  # fmt: skip
        L.append(f"- Actual: {code(c.actual_icao)} · settled by {c.settled_by} ({c.chain}, next "
                 f"from {code(c.next_origin_icao)}) · takeoff {_t(f.takeoff_at or f.departed_at)} "
                 f"· landed {_t(f.landed_at)}")  # fmt: skip
        L.append(f"- Coverage: seen in {c.seen}/{c.snapshots} snapshots "
                 f"({_num(c.coverage_pct)}%) · lead {_num(c.lead_minutes)} min · "
                 f"airport right: {c.airport_right}")  # fmt: skip
        w = [x for x in watches if x.flight_id == c.flight_id]
        for x in w:
            L.append(
                f"- Watch: {x.reason} from {_t(x.started_at)} to {_t(x.ended_at)} "
                f"({x.end_reason or 'open'}) · {x.detail}"
            )
        if e is not None:
            L.append(
                f"- Alert #{e.id}: {e.kind}, {e.state}, {e.basis or '–'}, conf "
                f"{e.confidence:.2f}, airport {code(e.airport_icao)} · opened "
                f"{_t(e.opened_at)} · confirmed {_t(e.confirmed_at)} · landed "
                f"{_t(e.landed_at)} at {code(e.landed_icao)} · closure {e.closure or '–'}"
            )
            for h in (e.history or [])[:12]:
                at = datetime.fromisoformat(h["at"]) if h.get("at") else None
                L.append(f"  - {_t(at)} {h.get('state')} {code(h.get('airport_icao'))} "
                         f"{h.get('basis') or ''} {h.get('confidence', 0):.2f}: "
                         f"{'; '.join(h.get('reasons', []))[:240]}")  # fmt: skip
        else:
            L.append("- No alert.")
        L.append("")

    # 10. All alerts --------------------------------------------------------------------
    L += ["## 10. Every alert of the period", ""]
    rows = []
    for e in events:
        f = fl_by_id.get(e.flight_id) or session.get(FlightRow, e.flight_id)
        c = closure_by_flight.get(e.flight_id)
        rows.append([e.id, _t(e.opened_at), e.flight_number or e.callsign,
                     f"{code(e.origin_icao)}-{code(e.planned_destination_icao)}", e.kind, e.state,
                     e.basis or "–", f"{e.confidence:.2f}", code(e.airport_icao),
                     _t(e.confirmed_at), code(e.landed_icao), e.closure or "–",
                     code(f.actual_destination_icao) if f else "–",
                     c.outcome if c else "not closed"])  # fmt: skip
    L += _table(["#", "opened", "flight", "route", "kind", "state", "basis", "conf", "airport",
                 "confirmed", "landed at", "closure", "FR24 actual", "verdict"], rows)  # fmt: skip

    # 11. Errors ------------------------------------------------------------------------
    L += ["## 11. Errors", ""]
    errs: dict[tuple, list] = {}
    for r in runs:
        for k, v in (r.errors or {}).items():
            key = (r.job, k, str(v)[:160])
            slot = errs.setdefault(key, [0, None])
            slot[0] += 1
            slot[1] = r.started_at
    rows = [[job, k, msg, n, _t(last)] for (job, k, msg), (n, last)
            in sorted(errs.items(), key=lambda kv: -kv[1][0])][:30]  # fmt: skip
    L += _table(["job", "where", "message", "times", "last"], rows)
    return "\n".join(L)


def main(argv: list[str] | None = None) -> None:
    from app.storage.db import session_scope

    parser = argparse.ArgumentParser(description="Markdown report of the monitor (database only)")
    parser.add_argument("--days", type=int, default=7, help="UTC days back, today included")
    args = parser.parse_args(argv)
    with session_scope() as s:
        print(build(s, args.days))


if __name__ == "__main__":
    main()
