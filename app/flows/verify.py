"""Flow 2b — route check before any alert (decision B11).

The routes file (VRS standing data) is community data matched on the callsign. Vueling
reuses its alphanumeric callsigns (VLG48QJ, VLG6YX) on other routes, so the file can be
stale. On 2026-11-29 it gave 3 wrong routes out of 3 suspects, and each one became a false
alert. So a route from the file is only a hint: before an alert is opened (or kept), the
route is checked with Flightradar24, which carries the airline's own flight data.

Cost: 1 credit per suspect flight (2 if FR24 only has it as ended), never per monitored
flight. Normal flights keep the file's route, shown as "unverified".

Outcomes:
- FR24 knows the flight and the route is the same -> verified, the alert may open;
- FR24 gives another origin or destination -> the route is corrected; detection runs again
  on the right route (usually nothing to report);
- FR24 has nothing, fails or its budget is spent -> no alert ("held"); retried later.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from app.flows.routes import route_from_summary
from app.sources.http import SourceError
from app.sources.models import FlightSummary, Route

logger = logging.getLogger(__name__)

VERIFIED_SOURCES = frozenset({"fr24"})
"""Route sources that carry the airline's own data. Everything else is a hint."""


def is_verified(route: Route | None) -> bool:
    return route is not None and route.source in VERIFIED_SOURCES


@dataclass(frozen=True)
class RouteCheck:
    route: Route | None
    """The provider's route, or None when it could not be checked."""
    changed: bool = False
    """Origin or destination differ from the route we had."""
    error: str | None = None

    @property
    def verified(self) -> bool:
        return self.route is not None


def _pick(rows: list[FlightSummary], callsign: str) -> FlightSummary | None:
    """The flight in the air now: same callsign, not ended, most recent first."""
    rows = [r for r in rows if r.callsign == callsign.upper()] or rows
    live = [r for r in rows if not r.ended] or rows
    return max(live, key=lambda r: r.first_seen or datetime.min.replace(tzinfo=UTC),
               default=None)  # fmt: skip


def check_route(route: Route, fr24) -> RouteCheck:
    if fr24 is None:
        return RouteCheck(None, error="FR24 not configured")
    try:
        rows = fr24.summaries_by_callsigns([route.callsign])
    except SourceError as exc:
        logger.warning("route check for %s failed: %s", route.callsign, exc)
        return RouteCheck(None, error=str(exc))
    summary = _pick(rows, route.callsign)
    checked = route_from_summary(summary) if summary else None
    if checked is None:
        return RouteCheck(None, error="FR24 has no route for this callsign")
    changed = (checked.origin.icao, checked.destination.icao) != (
        route.origin.icao,
        route.destination.icao,
    )
    return RouteCheck(checked, changed=changed)
