"""Loads OurAirports into the airports table: large and medium airports with an ICAO code.

    python -m app.storage.airports            # downloads the public CSV (no key)
    python -m app.storage.airports file.csv   # or reads a local copy

Data: https://ourairports.com/data/ (public domain).
"""

import csv
import io
import sys

import httpx
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.storage.tables import AirportRow

CSV_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
KINDS = {"large_airport", "medium_airport"}


def parse(text: str) -> list[AirportRow]:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        icao = (r.get("icao_code") or r.get("gps_code") or "").strip().upper()
        if r.get("type") not in KINDS or len(icao) != 4 or not icao.isalpha():
            continue
        try:
            lat, lon = float(r["latitude_deg"]), float(r["longitude_deg"])
        except (KeyError, ValueError):
            continue
        rows.append(
            AirportRow(
                icao=icao,
                iata=(r.get("iata_code") or "").strip().upper() or None,
                name=r.get("name", "")[:200],
                kind=r["type"],
                country=(r.get("iso_country") or "")[:2] or None,
                latitude=lat,
                longitude=lon,
            )
        )
    unique = {a.icao: a for a in rows}
    return list(unique.values())


def load(session: Session, text: str) -> int:
    rows = parse(text)
    session.execute(delete(AirportRow))
    session.add_all(rows)
    session.flush()
    return len(rows)


def main() -> None:
    from app.storage.db import session_scope

    if len(sys.argv) > 1:
        with open(sys.argv[1], encoding="utf-8") as f:
            text = f.read()
    else:
        text = httpx.get(CSV_URL, timeout=60, follow_redirects=True).text
    with session_scope() as session:
        print(f"{load(session, text)} airports loaded")


if __name__ == "__main__":
    main()
