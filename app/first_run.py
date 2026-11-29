"""First real run: one careful pass through the five sources, then a report.

    python -m app.first_run          # shows the plan and asks before any call
    python -m app.first_run --yes    # no question (for scripts)

Free calls first, paid ones after; every paid call goes through the same budget as the
cycle. A source without a key is skipped, a source that fails is noted, and the run never
stops halfway. The report is printed and saved to runs/first-run-<time>.json, with the real
shape of every response (shortened, no secrets) so the open questions get real answers:

1. Wingbits: largest area per query, and whether a batch of areas counts as one request.
2. OpenSky vs Wingbits: how many monitored aircraft each sees.
3. Route book (daily routes file, free): how many monitored flights have a route and how
   many fit the aircraft's position. (The adsb.lol routeset API answered empty on the first
   run and was replaced by this file.)
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.config import Settings, get_settings
from app.sources import routebook
from app.sources.convert import callsign_matches
from app.sources.factory import Sources, build_sources
from app.sources.http import SourceError
from app.sources.models import Airport
from app.sources.routebook import RouteBook

AREAS = [("bcn", 41.30, 2.10), ("mad", 40.50, -3.60)]
DEFAULT_SIDE_NM = 300
MAX_FR24_LOOKUPS = 3

PLAN = [
    ("Wingbits", "GET /v1/account/usage", "free"),
    ("Wingbits", "POST /v1/flights, 2 areas (Barcelona, Madrid) + usage again", "1-2 requests"),
    ("OpenSky", "token + GET /api/states/all, whole world", "4 credits"),
    ("Routes", "download routes file + airports (public files), look up callsigns", "free"),
    (
        "FR24",
        f"GET /api/usage + summary of up to {MAX_FR24_LOOKUPS} flights without a route",
        "up to 6 credits",
    ),  # fmt: skip
    ("AeroAPI", "GET /account/usage", "free"),
]


@dataclass
class Report:
    started_at: str
    airlines: list[str]
    steps: dict = field(default_factory=dict)
    answers: dict = field(default_factory=dict)
    exchanges: list = field(default_factory=list)

    def step(self, name: str, **data) -> None:
        self.steps.setdefault(name, {}).update(data)


def _record_all(sources: Sources, log: list) -> None:
    for client in (sources.opensky, sources.wingbits, sources.adsblol, sources.fr24,
                   sources.aeroapi):  # fmt: skip
        if client is None:
            continue
        for attr in ("_http", "_api", "_auth"):
            http = getattr(client, attr, None)
            if http is not None:
                http.recorder = log


def _guard(report: Report, name: str, fn) -> None:
    try:
        fn()
    except SourceError as exc:
        report.step(name, error=str(exc))
        print(f"  ! {name}: {exc}")


def load_book(settings: Settings) -> RouteBook:
    """Routes file and OurAirports, downloaded now; both public, no key, no quota."""
    import httpx

    from app.storage.airports import CSV_URL
    from app.storage.airports import parse as parse_airports

    text = httpx.get(CSV_URL, timeout=60, follow_redirects=True).text
    airports = {
        a.icao: Airport(a.icao, a.iata, a.name, a.latitude, a.longitude)
        for a in parse_airports(text)
    }
    return RouteBook(routebook.parse(routebook.download(settings.routes_url), settings.airlines),
                     airports)  # fmt: skip


def run(
    settings: Settings,
    sources: Sources,
    now: datetime | None = None,
    book: RouteBook | None = None,
) -> Report:
    now = now or datetime.now(UTC)
    airlines = settings.airlines
    report = Report(started_at=now.isoformat(), airlines=airlines)
    _record_all(sources, report.exchanges)
    seen: dict[str, tuple[float, float]] = {}  # callsign -> lat, lon

    # 1-2. Wingbits
    wb = sources.wingbits
    if wb is None:
        report.step("wingbits", skipped="no WINGBITS_API_KEY")
    else:

        def wingbits() -> None:
            before = wb.usage()
            report.step("wingbits", plan=before.extra.get("plan"),
                        rate_limit_per_minute=before.extra.get("rate_limit_per_minute"),
                        monthly_limit=before.limit, monthly_used_before=before.used,
                        max_area_nm=before.extra.get("max_area_nm"))  # fmt: skip
            side = min(wb.max_area_nm or DEFAULT_SIDE_NM, DEFAULT_SIDE_NM)
            areas = [
                {"alias": a, "by": "box", "la": la, "lo": lo, "w": side, "h": side, "unit": "nm"}
                for a, la, lo in AREAS
            ]
            result = wb.flights_batch(areas)
            after = wb.usage()
            per_area = {}
            for alias, states in result.items():
                mine = [s for s in states if callsign_matches(s.callsign, airlines)]
                per_area[alias] = {"aircraft": len(states), "monitored": len(mine)}
                for s in mine:
                    seen.setdefault(s.callsign, (s.latitude, s.longitude))
            spent = (after.used or 0) - (before.used or 0)
            report.step("wingbits", area_side_nm=side, areas=per_area, batch_cost=spent)
            report.answers["wingbits_max_area_nm"] = before.extra.get("max_area_nm")
            report.answers["wingbits_batch_counts_as"] = (
                "1 request" if spent == 1 else f"{spent} requests (one per area)"
            )

        _guard(report, "wingbits", wingbits)

    # 3. OpenSky
    if sources.opensky is None:
        report.step("opensky", skipped="no OPENSKY_CLIENT_ID/SECRET")
    else:

        def opensky() -> None:
            states = sources.opensky.states(None)
            mine = [s for s in states if callsign_matches(s.callsign, airlines)]
            for s in mine:
                seen.setdefault(s.callsign, (s.latitude, s.longitude))
            report.step("opensky", aircraft_world=len(states), monitored=len(mine),
                        credits_left_today=sources.opensky.remaining)  # fmt: skip
            report.answers["monitored_seen"] = {"opensky_world": len(mine)}

        _guard(report, "opensky", opensky)
    wb_seen = sum(
        a["monitored"] for a in report.steps.get("wingbits", {}).get("areas", {}).values()
    )
    report.answers.setdefault("monitored_seen", {})["wingbits_two_areas"] = wb_seen

    # 4. Route book
    routes = {}
    try:
        book = book or load_book(settings)
        planes = [(cs, la, lo) for cs, (la, lo) in seen.items()]
        routes = book.routes(planes)
        plausible = sum(1 for r in routes.values() if r.plausible)
        report.step("routes", file_routes=len(book), asked=len(planes), with_route=len(routes),
                    plausible=plausible,
                    examples={cs: f"{r.origin.icao}-{r.destination.icao}"
                              for cs, r in list(routes.items())[:5]})  # fmt: skip
        report.answers["routes_found"] = f"{len(routes)} of {len(planes)} ({plausible} plausible)"
    except Exception as exc:  # a download problem must not stop the run
        report.step("routes", error=str(exc))
        print(f"  ! routes: {exc}")

    # 5. FR24
    if sources.fr24 is None:
        report.step("fr24", skipped="no FR24_API_TOKEN")
    else:

        def fr24() -> None:
            usage = sources.fr24.usage("24h")
            missing = [cs for cs in seen if cs not in routes][:MAX_FR24_LOOKUPS]
            before = sources.budget.buckets["fr24"].used
            found = sources.fr24.summaries_by_callsigns(missing) if missing else []
            report.step("fr24", credits_24h_before=usage.used, asked=missing,
                        found={s.callsign: f"{s.origin_icao}-{s.planned_destination_icao}"
                               for s in found},
                        credits_charged=sources.budget.buckets["fr24"].used - before)  # fmt: skip

        _guard(report, "fr24", fr24)

    # 6. AeroAPI
    if sources.aeroapi is None:
        report.step("aeroapi", skipped="no AEROAPI_KEY")
    else:
        _guard(report, "aeroapi",
               lambda: report.step("aeroapi", key="accepted",
                                   cost_this_month_usd=sources.aeroapi.usage().used))  # fmt: skip

    report.step("budget", **sources.budget.snapshot())
    return report


def print_report(report: Report) -> None:
    print("\nResult")
    for name, data in report.steps.items():
        if name == "budget":
            continue
        print(f"  {name}")
        for k, v in data.items():
            print(f"    {k}: {v}")
    print("\nAnswers")
    for k, v in report.answers.items():
        print(f"  {k}: {v}")


def save(report: Report, folder: Path = Path("runs")) -> Path:
    folder.mkdir(exist_ok=True)
    stamp = datetime.fromisoformat(report.started_at).strftime("%Y%m%d-%H%M%S")
    path = folder / f"first-run-{stamp}.json"
    path.write_text(json.dumps(report.__dict__, indent=2, default=str))
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="do not ask before calling")
    args = parser.parse_args(argv)
    settings = get_settings()
    sources = build_sources(settings)
    configured = set(sources.configured())
    print(f"First real run · airlines {', '.join(settings.airlines)}\n")
    for src, call, cost in PLAN:
        key = src.lower().replace(".", "")
        needs_key = key not in {"routes"}
        mark = "   (skipped: no key)" if needs_key and key not in configured else ""
        print(f"  {src:<9} {call:<62} {cost}{mark}")
    if not args.yes:
        answer = input("\nMake these calls now? [y/N] ").strip().lower()
        if answer not in {"y", "yes", "s", "sim"}:
            print("Nothing was called.")
            return 1
    report = run(settings, sources)
    print_report(report)
    print(f"\nSaved: {save(report)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
