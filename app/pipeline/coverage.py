"""How much of each flight Wingbits saw: of the snapshots taken while the flight was expected
in the air (``expected.airborne``), the share in which it was found.

Used by the daily closure (stored per flight) and by the dashboard's Coverage tab.
"""

from sqlalchemy.orm import Session

from app.pipeline import expected
from app.sources.models import Airport
from app.storage import repo
from app.storage.tables import FlightRow


def by_flight(
    session: Session, airports: dict[str, Airport], flights: list[FlightRow]
) -> dict[int, tuple[int, int]]:
    """Flight id -> (snapshots while it flew, snapshots that saw it)."""
    if not flights:
        return {}
    windows = {f.id: expected.airborne(f, airports) for f in flights}
    start = min(w[0] for w in windows.values())
    end = max(w[1] for w in windows.values())
    runs = repo.snapshot_runs(session, start, end)
    seen = repo.seen_in_runs(session, [r.id for r in runs])
    out = {}
    for f in flights:
        a, b = windows[f.id]
        during = {r.id for r in runs if a <= repo.utc(r.started_at) <= b}
        out[f.id] = (len(during), len(seen.get(f.id, set()) & during))
    return out


def pct(snapshots: int, seen: int) -> float | None:
    return round(100 * seen / snapshots, 1) if snapshots else None
