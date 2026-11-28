"""Carrega o cadastro de aeroportos do OurAirports no banco (pacote 2, D20, Q9).

Uso:
    python scripts/load_airports.py                 # baixa o arquivo público
    python scripts/load_airports.py airports.csv    # usa um arquivo local
"""

import sys
from pathlib import Path

from sqlalchemy.orm import Session

from app.airports.ourairports import download_csv, parse_airports, upsert_airports
from app.repositories.db import get_engine


def main(argv: list[str]) -> None:
    if argv:
        lines = Path(argv[0]).read_text(encoding="utf-8").splitlines()
    else:
        lines = download_csv()
    airports = parse_airports(lines)
    with Session(get_engine()) as session:
        total = upsert_airports(session, airports)
    print(f"{total} aeroportos grandes e médios gravados.")


if __name__ == "__main__":
    main(sys.argv[1:])
