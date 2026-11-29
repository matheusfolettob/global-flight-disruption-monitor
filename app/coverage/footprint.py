"""Where the monitored airlines fly: the only cells worth looking at (decision B13).

Two independent measures per cell, and a cell is in scope when either passes its minimum:

- **planned**: how many of the airlines' routes (routes file, one per callsign) cross the
  cell or start/end in it. Known before any aircraft is seen, so it also covers the places
  where nobody receives the aircraft. Adding an airline (MONITORED_AIRLINES) adds its routes
  at the next start, so its cells appear on their own (Qantas -> Australia).
- **observed**: how many different monitored flights were seen in the cell per day, over
  the last 7 days, by any source.

The routes file lists far more callsigns than fly on a given day, so the two have their own
minimums (SCOPE_MIN_ROUTES and SCOPE_MIN_FLIGHTS_PER_DAY). A cell with an airport the
airlines serve is marked: low-altitude coverage there matters most (landings, diversions).
"""

from collections import defaultdict
from dataclasses import dataclass, field

from app.coverage.grid import cell_of, cells_along

DEFAULT_MIN_ROUTES = 10
DEFAULT_MIN_FLIGHTS_PER_DAY = 3


@dataclass
class CellPlan:
    routes: int = 0
    airlines: set[str] = field(default_factory=set)
    airports: set[str] = field(default_factory=set)
    """ICAO codes of airports the airlines serve inside this cell."""


def planned(route_rows, airports: dict) -> dict[str, CellPlan]:
    """``route_rows``: (callsign, airline_icao, 'LEMD-LEBL-...'); ``airports``: icao -> Airport.

    Each route counts once per cell, however many legs or stops it has there.
    """
    cells: dict[str, CellPlan] = defaultdict(CellPlan)
    leg_cells: dict[tuple[str, str], set[str]] = {}
    for callsign, airline, codes in route_rows:
        stops = [airports.get(c) for c in codes.split("-")]
        stops = [a for a in stops if a is not None and a.latitude is not None]
        touched: set[str] = set()
        for a in stops:
            cell = cell_of(a.latitude, a.longitude)
            cells[cell].airports.add(a.icao)
            touched.add(cell)
        for a, b in zip(stops, stops[1:], strict=False):
            key = (a.icao, b.icao)
            if key not in leg_cells:
                leg_cells[key] = cells_along(a.latitude, a.longitude, b.latitude, b.longitude)
            touched |= leg_cells[key]
        airline = airline or callsign[:3]
        for cell in touched:
            cells[cell].routes += 1
            cells[cell].airlines.add(airline)
    return dict(cells)


@dataclass(frozen=True)
class ScopeCell:
    cell: str
    planned_routes: int
    observed_per_day: float
    airports: tuple[str, ...]
    airlines: tuple[str, ...]
    reason: str  # "planned", "observed" or "both"


def scope(
    plan: dict[str, CellPlan],
    observed_per_day: dict[str, float],
    min_routes: int = DEFAULT_MIN_ROUTES,
    min_flights_per_day: float = DEFAULT_MIN_FLIGHTS_PER_DAY,
) -> list[ScopeCell]:
    out = []
    for cell in set(plan) | set(observed_per_day):
        p = plan.get(cell, CellPlan())
        seen = observed_per_day.get(cell, 0.0)
        by_plan, by_seen = p.routes >= min_routes, seen >= min_flights_per_day
        if not (by_plan or by_seen):
            continue
        reason = "both" if by_plan and by_seen else "planned" if by_plan else "observed"
        out.append(ScopeCell(cell, p.routes, round(seen, 1), tuple(sorted(p.airports)),
                             tuple(sorted(p.airlines)), reason))  # fmt: skip
    return sorted(out, key=lambda c: (-max(c.planned_routes / 10, c.observed_per_day), c.cell))
