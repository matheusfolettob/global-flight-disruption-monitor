"""Listing (B19): every 30 minutes, the airline's flights FR24 first saw since the last time.

    window  from the last listing's end (never more than LISTING_BACKFILL_HOURS back)
            to now - LISTING_LAG_MINUTES, in whole minutes (a flight seen a minute ago may
            not be searchable yet)
    call    FR24 flight summary light, operating_as=VLG, one 15-minute window at a time; a
            full window (20 rows, the Explorer page) is asked again in halves (FR24Client)
    cost    1 credit per flight still flying, 2 per flight already landed, 1 per empty window;
            each flight once, because windows never overlap (matched on first_seen)

Progress is kept window by window: if FR24 fails halfway, the next listing starts at the
first window that failed, so nothing already paid for is asked again.

Every flight brings its route, registration, transponder hex and, if it already took off,
the takeoff time: what the snapshot needs to look for it and the closure to chain it.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.pipeline.context import Context
from app.sources.fr24 import windows
from app.sources.http import SourceError
from app.storage import repo
from app.storage.tables import RunRow

logger = logging.getLogger("listing")

WINDOW = timedelta(minutes=15)
MIN_PERIOD = timedelta(minutes=1)


def period(ctx: Context, session: Session, now: datetime) -> tuple[datetime, datetime]:
    s = ctx.settings
    until = (now - timedelta(minutes=s.listing_lag_minutes)).replace(second=0, microsecond=0)
    floor = until - timedelta(hours=s.listing_backfill_hours)
    since = max(repo.listing_cursor(session) or floor, floor)
    return since, until


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
    fr24 = ctx.sources.fr24
    if fr24 is None:
        errors["fr24"] = "no FR24_API_TOKEN: nothing to list"
        return {}
    since, until = period(ctx, session, now)
    if until - since < MIN_PERIOD:
        return None
    stats = {"since": since.isoformat(), "until": since.isoformat(), "listed": 0, "new": 0}
    for a, b in windows(since, until, WINDOW):
        for airline in ctx.settings.airlines:
            try:
                rows = fr24.summaries_by_operator(airline, a, b)
            except SourceError as exc:  # the next listing starts again at this window
                errors[f"fr24:{airline}"] = str(exc)
                return stats
            stats["listed"] += len(rows)
            stats["new"] += repo.upsert_summaries(session, rows, airline, now)
        stats["until"] = b.isoformat()
    logger.info("listed %s flights (%s new) first seen %s-%s", stats["listed"], stats["new"],
                since.strftime("%H:%M"), until.strftime("%H:%M"))  # fmt: skip
    return stats
