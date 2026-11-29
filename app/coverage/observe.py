"""Free clues of where OpenSky does not see (decision B13): nothing here calls an API.

Every cycle already has OpenSky's whole-world snapshot. From it:

- **lost**: a monitored aircraft that was airborne disappears from OpenSky for 4 minutes or
  more. The cell of its last position is a hole (below 10,000 ft: a low-altitude hole, the
  kind that hides landings, as AZU2732 near Caxias do Sul on 2026-11-29).
- **found**: the same aircraft comes back while still airborne, somewhere else.

Counted per cell and hour, together with how many aircraft (all airlines) OpenSky sees there,
high and low. Phase 2 uses these counts to pick the cells to test with Wingbits.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.coverage.grid import cell_of
from app.sources.models import AircraftState

LOW_FT = 10_000
LOST_AFTER = timedelta(minutes=4)
FORGET_AFTER = timedelta(hours=3)


def is_low(s: AircraftState) -> bool:
    return s.on_ground or (s.altitude_ft is not None and s.altitude_ft < LOW_FT)


@dataclass(frozen=True)
class Clue:
    kind: str  # "lost" or "found"
    cell: str
    callsign: str
    low: bool
    at: datetime
    gap_minutes: float | None = None


@dataclass
class Tracker:
    """Remembers the last OpenSky position of each monitored aircraft between cycles."""

    last: dict[str, AircraftState] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)

    def update(self, now: datetime, seen: dict[str, AircraftState]) -> list[Clue]:
        clues: list[Clue] = []
        for callsign, s in seen.items():
            before = self.last.get(callsign)
            if callsign in self.missing:
                self.missing.discard(callsign)
                if not s.on_ground and before is not None:
                    gap = (s.observed_at - before.observed_at).total_seconds() / 60
                    clues.append(Clue("found", cell_of(s.latitude, s.longitude), callsign,
                                      is_low(s), s.observed_at, round(gap, 1)))  # fmt: skip
            self.last[callsign] = s
        for callsign, s in list(self.last.items()):
            if callsign in seen:
                continue
            absent = now - s.observed_at
            if absent > FORGET_AFTER:
                del self.last[callsign]
                self.missing.discard(callsign)
            elif absent >= LOST_AFTER and callsign not in self.missing and not s.on_ground:
                self.missing.add(callsign)
                clues.append(Clue("lost", cell_of(s.latitude, s.longitude), callsign, is_low(s),
                                  s.observed_at))  # fmt: skip
        return clues


def opensky_counts(states: list[AircraftState], cells: set[str]) -> dict[str, dict]:
    """Aircraft OpenSky sees in each cell of ``cells`` (all airlines), high and low."""
    out: dict[str, dict] = {}
    for s in states:
        cell = cell_of(s.latitude, s.longitude)
        if cell not in cells:
            continue
        c = out.setdefault(cell, {"opensky_all": 0, "opensky_low": 0})
        c["opensky_all"] += 1
        c["opensky_low"] += is_low(s)
    return out
