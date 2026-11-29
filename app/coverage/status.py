"""Phase 2 (B13): what a Wingbits test says about a cell, and when the answer counts.

A test asks Wingbits for one cell and compares it with OpenSky's snapshot of the same cycle.
Each test gives a candidate status; a cell's status changes only after 3 tests in a row agree.

    opensky_covers   OpenSky sees (about) everything Wingbits sees: no Wingbits needed
    wingbits_adds    Wingbits sees aircraft OpenSky does not: Wingbits collects this cell
    unseen           nobody sees anything there, while the airlines fly there: either no
                     traffic or no receiver; a suspect there goes straight to FR24
    unknown          not validated yet

A test with nobody in the cell while OpenSky did see traffic there in the last 24 h says
nothing (quiet hour) and is ignored.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.coverage.grid import cell_of
from app.coverage.observe import is_low
from app.sources.convert import callsign_matches
from app.sources.models import AircraftState

AGREE = 3
RETEST = {
    "unknown": timedelta(minutes=10),
    "pending": timedelta(minutes=10),
    "opensky_covers": timedelta(hours=24),
    "wingbits_adds": timedelta(hours=24),
    "unseen": timedelta(hours=24),
}
MIN_EXTRA = 2
MIN_EXTRA_SHARE = 0.2


@dataclass(frozen=True)
class TestResult:
    candidate: str | None
    opensky: int
    wingbits: int
    both: int
    only_opensky: int
    only_wingbits: int
    monitored_only_opensky: int
    monitored_only_wingbits: int
    monitored_both: int
    low_only_wingbits: int

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def classify(
    cell: str,
    opensky: list[AircraftState],
    wingbits: list[AircraftState],
    airlines: list[str],
    opensky_seen_24h: int,
) -> TestResult:
    os_by = {s.icao24: s for s in opensky if cell_of(s.latitude, s.longitude) == cell}
    wb_by = {s.icao24: s for s in wingbits if cell_of(s.latitude, s.longitude) == cell}
    both = set(os_by) & set(wb_by)
    only_os, only_wb = set(os_by) - both, set(wb_by) - both
    mon = lambda h, by: callsign_matches(by[h].callsign, airlines)  # noqa: E731
    m_only_wb = sum(mon(h, wb_by) for h in only_wb)
    union = len(os_by) + len(only_wb)
    if union == 0:
        candidate = None if opensky_seen_24h else "unseen"
    elif m_only_wb >= 1 or (len(only_wb) >= MIN_EXTRA and len(only_wb) >= MIN_EXTRA_SHARE * union):
        candidate = "wingbits_adds"
    else:
        candidate = "opensky_covers"
    return TestResult(
        candidate=candidate,
        opensky=len(os_by),
        wingbits=len(wb_by),
        both=len(both),
        only_opensky=len(only_os),
        only_wingbits=len(only_wb),
        monitored_only_opensky=sum(mon(h, os_by) for h in only_os),
        monitored_only_wingbits=m_only_wb,
        monitored_both=sum(mon(h, wb_by) for h in both),
        low_only_wingbits=sum(is_low(wb_by[h]) for h in only_wb),
    )


@dataclass
class CellState:
    status: str = "unknown"
    candidate: str | None = None
    streak: int = 0
    tests: int = 0


def apply(state: CellState, result: TestResult, now: datetime) -> tuple[CellState, datetime]:
    """New state and when to test again. Inconclusive tests change nothing but the count."""
    state = CellState(state.status, state.candidate, state.streak, state.tests + 1)
    if result.candidate is not None:
        if result.candidate == state.candidate:
            state.streak += 1
        else:
            state.candidate, state.streak = result.candidate, 1
        if state.streak >= AGREE:
            state.status = state.candidate
    pending = state.candidate is not None and state.candidate != state.status
    key = "pending" if pending else state.status
    return state, now + RETEST[key]
