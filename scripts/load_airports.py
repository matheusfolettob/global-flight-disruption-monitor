"""Loads the OurAirports airport list into the database (package 2, D20, Q9).

Usage:
    python scripts/load_airports.py                 # downloads the public file
    python scripts/load_airports.py airports.csv    # uses a local file
    python scripts/load_airports.py --if-empty      # only loads if the list is empty

With ``--if-empty`` (used by Docker Compose on every start), a download failure only prints a
warning: the system starts anyway, with whatever airports it already has.
"""

import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.airports.ourairports import download_csv, parse_airports, upsert_airports
from app.repositories import models as m
from app.repositories.db import get_engine

# The simulator stores a handful of airports; below this the list counts as empty.
MIN_LOADED = 100


def main(argv: list[str]) -> None:
    if_empty = "--if-empty" in argv
    argv = [a for a in argv if a != "--if-empty"]
    if if_empty:
        with Session(get_engine()) as session:
            total = session.scalar(select(func.count()).select_from(m.Airport)) or 0
        if total >= MIN_LOADED:
            print(f"Airport list already has {total} airports; nothing to do.")
            return
    try:
        if argv:
            lines = Path(argv[0]).read_text(encoding="utf-8").splitlines()
        else:
            lines = download_csv()
    except OSError as exc:
        if not if_empty:
            raise
        print(f"Warning: could not download the airports ({exc}). Continuing without them.")
        return
    airports = parse_airports(lines)
    with Session(get_engine()) as session:
        total = upsert_airports(session, airports)
    print(f"{total} large and medium airports stored.")


if __name__ == "__main__":
    main(sys.argv[1:])
