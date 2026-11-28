"""Carrega o cadastro de aeroportos do OurAirports no banco (pacote 2, D20, Q9).

Uso:
    python scripts/load_airports.py                 # baixa o arquivo público
    python scripts/load_airports.py airports.csv    # usa um arquivo local
    python scripts/load_airports.py --if-empty      # só carrega se o cadastro estiver vazio

Com ``--if-empty`` (usado pelo Docker Compose a cada subida), uma falha de download só gera
um aviso: o sistema sobe assim mesmo, com os aeroportos que já tiver.
"""

import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.airports.ourairports import download_csv, parse_airports, upsert_airports
from app.repositories import models as m
from app.repositories.db import get_engine

# O simulador grava uns poucos aeroportos; abaixo disso o cadastro é considerado vazio.
MIN_LOADED = 100


def main(argv: list[str]) -> None:
    if_empty = "--if-empty" in argv
    argv = [a for a in argv if a != "--if-empty"]
    if if_empty:
        with Session(get_engine()) as session:
            total = session.scalar(select(func.count()).select_from(m.Airport)) or 0
        if total >= MIN_LOADED:
            print(f"Cadastro já tem {total} aeroportos; nada a fazer.")
            return
    try:
        if argv:
            lines = Path(argv[0]).read_text(encoding="utf-8").splitlines()
        else:
            lines = download_csv()
    except OSError as exc:
        if not if_empty:
            raise
        print(f"Aviso: não consegui baixar os aeroportos ({exc}). Seguindo sem eles.")
        return
    airports = parse_airports(lines)
    with Session(get_engine()) as session:
        total = upsert_airports(session, airports)
    print(f"{total} aeroportos grandes e médios gravados.")


if __name__ == "__main__":
    main(sys.argv[1:])
