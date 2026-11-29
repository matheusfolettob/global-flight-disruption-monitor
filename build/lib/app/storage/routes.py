"""Loads the daily routes file into the routes table, for the monitored airlines only.

    python -m app.storage.routes            # downloads routes.csv.gz (public, no key)
    python -m app.storage.routes file.csv   # or reads a local copy

Run on every start and once a day; changing MONITORED_AIRLINES needs a reload.
"""

import sys
from datetime import UTC, datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import get_settings
from app.sources.routebook import download, parse
from app.storage.tables import RouteRowTable


def load(session: Session, text: str, airlines: list[str], now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    rows = parse(text, airlines)
    session.execute(delete(RouteRowTable))
    session.add_all(
        RouteRowTable(
            callsign=r.callsign,
            airline_icao=r.airline_icao,
            number=r.number,
            airport_codes="-".join(r.airports),
            loaded_at=now,
        )
        for r in rows.values()
    )
    session.flush()
    return len(rows)


def main() -> None:
    from app.storage.db import session_scope

    settings = get_settings()
    if len(sys.argv) > 1:
        with open(sys.argv[1], encoding="utf-8") as f:
            text = f.read()
    else:
        text = download(settings.routes_url)
    with session_scope() as session:
        count = load(session, text, settings.airlines)
    print(f"{count} routes loaded for {', '.join(settings.airlines)}")


if __name__ == "__main__":
    main()
