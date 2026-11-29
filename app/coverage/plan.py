"""Phases 2 and 3 (B13): which cells Wingbits is asked about, and when.

Two kinds of request, each with up to 80 cells (one Wingbits request each):

- **collect**: the cells whose validated status is ``wingbits_adds``, most valuable first,
  every 2 minutes. Their aircraft join the positions, and each answer is also a new test of
  the cell (if Wingbits stops adding, 3 agreeing answers take the cell out).
- **probe**: the cells due for a test, most suspicious first: never tested, then the ones
  whose answer is changing, then the rest. Every 2 minutes while cells are still unknown or
  changing, every 10 minutes after that.

Budget: about 720 collect + 144 probe requests a day (~26,000 a month of the 30,000); when
the month runs ahead of the plan both intervals stretch by the same factor (``pace``).
"""

from datetime import datetime, timedelta

MAX_CELLS = 80
COLLECT_EVERY = timedelta(minutes=2)
PROBE_EVERY = timedelta(minutes=10)
PROBE_EVERY_WHILE_LEARNING = timedelta(minutes=2)
SLACK = timedelta(seconds=20)


def _utc(dt):
    from datetime import UTC

    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def value(scope_row) -> float:
    """How much the airlines use a cell: flights seen a day, or routes planned / 10."""
    return max(scope_row.observed_per_day, scope_row.planned_routes / 10)


def pace(used: float, limit: float, now: datetime) -> float:
    """1.0 when the month is on track; above 1 the intervals are stretched by that factor."""
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    elapsed = max((now - start) / (nxt - start), 1 / 720)
    expected = limit * elapsed
    return max(1.0, used / expected) if expected else 1.0


def learning(scope_rows, statuses) -> bool:
    for c in scope_rows:
        st = statuses.get(c.cell)
        if st is None or st.status == "unknown" or (st.candidate and st.candidate != st.status):
            return True
    return False


def collect_cells(scope_rows, statuses, limit: int = MAX_CELLS) -> list[str]:
    adds = [c for c in scope_rows if (st := statuses.get(c.cell)) and st.status == "wingbits_adds"]
    return [c.cell for c in sorted(adds, key=value, reverse=True)[:limit]]


def probe_cells(scope_rows, statuses, last24: dict, now: datetime, exclude=(),
                limit: int = MAX_CELLS) -> list[str]:  # fmt: skip
    scored = []
    for c in scope_rows:
        if c.cell in exclude:
            continue
        st = statuses.get(c.cell)
        if st is not None and st.next_test_at is not None and _utc(st.next_test_at) > now:
            continue
        if st is None or (st.status == "unknown" and not st.candidate):
            base = 100
        elif st.candidate and st.candidate != st.status:
            base = 80
        else:
            base = 10
        clues = last24.get(c.cell, {})
        score = base + 5 * clues.get("lost_low", 0) + 2 * clues.get("lost", 0) + value(c)
        scored.append((score, c.cell))
    return [cell for _, cell in sorted(scored, reverse=True)[:limit]]


def due(last: datetime | None, every: timedelta, now: datetime, stretch: float) -> bool:
    return last is None or now - last >= every * stretch - SLACK
