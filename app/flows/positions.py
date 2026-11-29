"""Flow 1 — positions of the monitored airlines.

The primary source is asked first; if it fails (down, out of quota, key refused) the backup is
asked. Which is primary is a setting until the coverage test decides it.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from app.sources.http import SourceError
from app.sources.models import AircraftState

logger = logging.getLogger(__name__)

Fetcher = Callable[[list[str]], list[AircraftState]]


@dataclass
class PositionsResult:
    source: str | None
    states: list[AircraftState] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def by_callsign(self) -> dict[str, AircraftState]:
        """Latest state per callsign (an aircraft seen twice keeps the newest)."""
        out: dict[str, AircraftState] = {}
        for s in self.states:
            if s.callsign and (
                s.callsign not in out or s.observed_at > out[s.callsign].observed_at
            ):
                out[s.callsign] = s
        return out


def collect(airlines: list[str], fetchers: list[tuple[str, Fetcher]]) -> PositionsResult:
    """``fetchers``: (name, function(airlines) -> states), in order of preference."""
    errors: dict[str, str] = {}
    for name, fetch in fetchers:
        try:
            states = fetch(airlines)
        except SourceError as exc:
            logger.warning("positions from %s failed: %s", name, exc)
            errors[name] = str(exc)
            continue
        logger.info("positions from %s: %s aircraft of %s", name, len(states), ",".join(airlines))
        return PositionsResult(source=name, states=states, errors=errors)
    return PositionsResult(source=None, errors=errors)


def default_fetchers(sources, settings, primary: str = "opensky") -> list[tuple[str, Fetcher]]:
    """OpenSky (whole world, or OPENSKY_BBOX) and Wingbits (WINGBITS_BBOX), primary first."""
    available: dict[str, Fetcher] = {}
    if sources.opensky is not None:
        available["opensky"] = lambda a: sources.opensky.airline_states(a, settings.opensky_area)
    if sources.wingbits is not None and settings.wingbits_area is not None:
        available["wingbits"] = lambda a: sources.wingbits.airline_states(a, settings.wingbits_area)
    order = [primary] + [n for n in available if n != primary]
    return [(n, available[n]) for n in order if n in available]
