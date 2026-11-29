"""Flow 2 — planned origin and destination of each callsign, looked up once.

Route book first (the daily routes file, looked up locally, free). Callsigns it does not
know, or whose route does not fit the current position, go to the Flightradar24 flight
summary (1 credit per live flight). Routes already known are passed in ``known`` and never
looked up again.
"""

import logging
from dataclasses import dataclass, field

from app.sources.http import SourceError
from app.sources.models import AircraftState, Airport, Route

logger = logging.getLogger(__name__)


@dataclass
class RoutesResult:
    routes: dict[str, Route] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def route_from_summary(summary) -> Route | None:
    if not summary.callsign or not summary.origin_icao or not summary.planned_destination_icao:
        return None
    return Route(
        callsign=summary.callsign,
        source="fr24",
        origin=Airport(icao=summary.origin_icao),
        destination=Airport(icao=summary.planned_destination_icao),
        airline_icao=summary.operating_as,
        flight_number=summary.flight,
        plausible=True,
        fr24_id=summary.fr24_id,
    )


def identify(
    states: dict[str, AircraftState],
    book=None,
    fr24=None,
    known: dict[str, Route] | None = None,
    use_fr24_for_implausible: bool = True,
) -> RoutesResult:
    known = known or {}
    todo = {cs: s for cs, s in states.items() if cs not in known}
    result = RoutesResult()
    if not todo:
        return result

    found: dict[str, Route] = {}
    if book is not None:
        try:
            found = book.routes([(cs, s.latitude, s.longitude) for cs, s in todo.items()])
        except SourceError as exc:
            logger.warning("route book failed: %s", exc)
            result.errors["routebook"] = str(exc)

    for cs, route in found.items():
        if route.plausible is False and use_fr24_for_implausible and fr24 is not None:
            continue  # ask FR24 instead of trusting a route that does not fit the position
        result.routes[cs] = route

    ask_fr24 = [cs for cs in todo if cs not in result.routes]
    if ask_fr24 and fr24 is not None:
        try:
            for summary in fr24.summaries_by_callsigns(ask_fr24):
                route = route_from_summary(summary)
                if route and route.callsign in todo:
                    result.routes[route.callsign] = route
        except SourceError as exc:
            logger.warning("FR24 routes failed: %s", exc)
            result.errors["fr24"] = str(exc)

    # Last resort: keep an implausible route-book route rather than nothing, flagged as such.
    for cs, route in found.items():
        result.routes.setdefault(cs, route)
    result.missing = [cs for cs in todo if cs not in result.routes]
    return result
