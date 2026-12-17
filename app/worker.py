"""The worker: runs the four jobs, each on its own clock, in one process (B19-B21).

    python -m app.worker                  runs until stopped (docker compose service "worker")
    python -m app.worker --once snapshot  one run of one job, then exit

    listing   every LISTING_EVERY_MINUTES  (30)   FR24 list of the airline's flights
    snapshot  every SNAPSHOT_EVERY_MINUTES (15)   Wingbits look at the whole network
    watch     every WATCH_EVERY_MINUTES    (2)    Wingbits look at the watched flights
    closure   every hour, acts once a day         settles yesterday (after 10:00 UTC)

One process means one budget in memory: every job checks it before a paid call, and the
spending is saved after each run (``source_usage``), so a restart forgets nothing. Each run
leaves a row in ``runs`` with its counts, its cost per source and its errors; a job with
nothing to do (an empty watch list, a closure not due) leaves none.
"""

import argparse
import logging
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.config import Settings, get_settings
from app.notify import ses_mailer
from app.pipeline import closure, listing, snapshot, watch
from app.pipeline.context import Context
from app.sources.factory import build_sources
from app.storage import repo
from app.storage.db import session_scope

logger = logging.getLogger("worker")

USAGE_SYNC_EVERY = timedelta(hours=1)


@dataclass
class Job:
    name: str
    every: timedelta
    run: Callable
    next_at: datetime | None = None


def jobs(settings: Settings) -> list[Job]:
    """In the order they run when several are due: the list feeds the snapshot."""
    return [
        Job("listing", timedelta(minutes=settings.listing_every_minutes), listing.run),
        Job("snapshot", timedelta(minutes=settings.snapshot_every_minutes), snapshot.run),
        Job("watch", timedelta(minutes=settings.watch_every_minutes), watch.run),
        Job("closure", timedelta(hours=1), closure.run),
    ]


def execute(ctx: Context, job: Job, now: datetime | None = None) -> dict | None:
    """One run of one job in one transaction; a failure is logged and stored, never raised."""
    now = now or datetime.now(UTC)
    budget = ctx.sources.budget
    errors: dict[str, str] = {}
    try:
        with session_scope() as session:
            repo.load_budget(session, budget)
            if not ctx.airports:
                ctx.airports = repo.airports(session)
            before = {k: b.used for k, b in budget.buckets.items()}
            run = repo.start_run(session, job.name, now)
            stats = job.run(ctx, session, run, now, errors)
            if stats is None:  # nothing to do this time
                session.delete(run)
                return None
            run.finished_at = datetime.now(UTC)
            run.stats, run.errors, run.ok = stats, errors, not errors
            run.spent = {k: round(b.used - before.get(k, 0), 4) for k, b in budget.buckets.items()
                         if b.used - before.get(k, 0)}  # fmt: skip
            repo.save_budget(session, budget, now)
            return stats
    except Exception as exc:
        logger.exception("%s failed", job.name)
        with session_scope() as session:
            run = repo.start_run(session, job.name, now)
            run.ok, run.finished_at = False, datetime.now(UTC)
            run.errors = {**errors, "crash": f"{type(exc).__name__}: {exc}"[:500]}
            repo.save_budget(session, budget, now)
        return None


def sync_usage(ctx: Context) -> None:
    """Free calls: trust what FR24 and Wingbits say was spent (also after a manual call)."""
    for name in ("fr24", "wingbits"):
        client = getattr(ctx.sources, name)
        if client is None:
            continue
        try:
            client.usage()
        except Exception as exc:
            logger.warning("usage of %s: %s", name, exc)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Runs the monitor's jobs")
    parser.add_argument("--once", choices=["listing", "snapshot", "watch", "closure"],
                        help="one run of this job, then exit")  # fmt: skip
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")  # fmt: skip
    if settings.run_mode != "live":
        raise SystemExit("RUN_MODE is not 'live' in .env: the worker only runs with real sources.")
    ctx = Context(settings, build_sources(settings), mailer=ses_mailer(settings))
    logger.info("sources: %s · airlines: %s", ", ".join(ctx.sources.configured()) or "none",
                ", ".join(settings.airlines))  # fmt: skip
    logger.info("alert e-mails: %s", f"on, to {len(settings.alert_recipients)} address(es)"
                if ctx.mailer else "off (ALERT_EMAIL_TO / ALERT_EMAIL_FROM not set)")  # fmt: skip
    schedule = jobs(settings)
    if args.once:
        job = next(j for j in schedule if j.name == args.once)
        print(execute(ctx, job))
        return

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True
        logger.info("stopping after the current job")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    synced_at: datetime | None = None
    while not stopping:
        now = datetime.now(UTC)
        if synced_at is None or now - synced_at >= USAGE_SYNC_EVERY:
            sync_usage(ctx)
            synced_at = now
        for job in schedule:
            if stopping:
                break
            if job.next_at is None or now >= job.next_at:
                execute(ctx, job)
                job.next_at = now + job.every
        wake = min(j.next_at for j in schedule)
        while not stopping and datetime.now(UTC) < wake:
            time.sleep(1)


if __name__ == "__main__":
    main()
