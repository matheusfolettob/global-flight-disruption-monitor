"""Cadastro de aeroportos a partir do OurAirports (dados públicos, sem chave).

Só entram aeroportos grandes e médios com código ICAO: são os únicos que podem ser
alternado candidato (Q9). Rodar de novo atualiza nome e coordenadas sem duplicar.
"""

import csv
import io
import re
import urllib.request
import uuid
from collections.abc import Iterable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain.models import Airport
from app.repositories import models as m

OURAIRPORTS_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
ALLOWED_TYPES = frozenset({"large_airport", "medium_airport"})
_ICAO = re.compile(r"^[A-Z]{4}$")
_IATA = re.compile(r"^[A-Z]{3}$")


def _icao(row: dict[str, str]) -> str | None:
    # Versões novas do arquivo têm a coluna icao_code; nas antigas o código vem em gps_code.
    for column in ("icao_code", "gps_code", "ident"):
        value = (row.get(column) or "").strip().upper()
        if _ICAO.match(value):
            return value
    return None


def parse_airports(lines: Iterable[str]) -> list[Airport]:
    """Lê o CSV do OurAirports e devolve só os aeroportos grandes e médios com ICAO."""
    airports: dict[str, Airport] = {}
    for row in csv.DictReader(lines):
        if row.get("type") not in ALLOWED_TYPES:
            continue
        icao = _icao(row)
        if icao is None:
            continue
        try:
            latitude = float(row["latitude_deg"])
            longitude = float(row["longitude_deg"])
        except (KeyError, ValueError):
            continue
        iata = (row.get("iata_code") or "").strip().upper()
        country = (row.get("iso_country") or "").strip().upper()
        airports[icao] = Airport(
            icao_code=icao,
            iata_code=iata if _IATA.match(iata) else None,
            name=(row.get("name") or icao).strip()[:200],
            latitude=latitude,
            longitude=longitude,
            country_code=country if len(country) == 2 else None,
        )
    return list(airports.values())


def download_csv(url: str = OURAIRPORTS_URL, timeout: float = 60) -> list[str]:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 (URL fixa)
        return io.TextIOWrapper(response, encoding="utf-8").read().splitlines()


def upsert_airports(session: Session, airports: list[Airport]) -> int:
    """Grava ou atualiza os aeroportos pelo código ICAO. Devolve quantos foram enviados."""
    for a in airports:
        values = {
            "iata_code": a.iata_code,
            "name": a.name,
            "latitude": a.latitude,
            "longitude": a.longitude,
            "country_code": a.country_code,
        }
        session.execute(
            insert(m.Airport)
            .values(id=uuid.uuid4(), icao_code=a.icao_code, **values)
            .on_conflict_do_update(index_elements=["icao_code"], set_=values)
        )
    session.commit()
    return len(airports)
