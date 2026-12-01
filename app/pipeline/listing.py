"""Listing (B19): every 30 minutes, the airline's flights FR24 first saw since the last time.

    window  from the last listing's end (never more than LISTING_BACKFILL_HOURS back)
            to now - LISTING_LAG_MINUTES (a flight seen a minute ago may not be searchable yet)
    call    FR24 flight summary light, operating_as=VLG, in 15-minute windows; a full window
            (20 rows, the Explorer page) is asked again in halves (FR24Client)
    cost    1 credit per flight still flying, 2 per flight already landed, 1 per empty window;
            each flight once, because windows never overlap (matched on first_seen)

Every flight brings its route, registration, transponder hex and, if it already took off,
the takeoff time: what the snapshot needs to look for it and the closure to chain it.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.pipeline.context import Context
from app.sources.http import SourceError
from app.storage import repo
from app.storage.tables import RunRow

logger = logging.getLogger("listing")

MIN_WINDOW = timedelta(minutes=1)


def window(ctx: Context, session: Session, now: datetime) -> tuple[datetime, datetime]:
    s = ctx.settings
    until = now - timedelta(minutes=s.listing_lag_minutes)
    floor = until - timedelta(hours=s.listing_backfill_hours)
    since = max(repo.listing_cursor(session) or floor, floor)
    return since, until


def run(ctx: Context, session: Session, run: RunRow, now: datetime, errors: dict) -> dict | None:
    fr24 = ctx.sources.fr24
    if fr24 is None:
        errors["fr24"] = "no FR24_API_TOKEN: nothing to list"
        return {}
    since, until = window(ctx, session, now)
    if until - since < MIN_WINDOW:
        return None
    stats = {"since": since.isoformat(), "until": since.isoformat(), "listed": 0, "new": 0}
    for airline in ctx.settings.airlines:
        try:
            rows = fr24.summaries_by_operator(airline, since, until)
        except SourceError as exc:  # the cursor stays: the next run asks this window again
            errors[f"fr24:{airline}"] = str(exc)
            return stats
        stats["listed"] += len(rows)
        stats["new"] += repo.upsert_summaries(session, rows, airline, now)
    stats["until"] = until.isoformat()
    logger.info("listed %s flights (%s new) first seen %s-%s", stats["listed"], stats["new"],
                since.strftime("%H:%M"), until.strftime("%H:%M"))  # fmt: skip
    return stats
