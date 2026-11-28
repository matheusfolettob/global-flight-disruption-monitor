"""Leitura do CSV do OurAirports (Q9: só aeroportos grandes e médios com ICAO)."""
# ruff: noqa: E501  (linhas do CSV de exemplo)

import os

import pytest

from app.airports.ourairports import parse_airports

CSV = """\
"id","ident","type","name","latitude_deg","longitude_deg","elevation_ft","continent","iso_country","iso_region","municipality","scheduled_service","icao_code","iata_code","gps_code","local_code","home_link","wikipedia_link","keywords"
1,"LEBL","large_airport","Josep Tarradellas Barcelona-El Prat Airport",41.2971,2.07846,12,"EU","ES","ES-CT","Barcelona","yes","LEBL","BCN","LEBL","","","",""
2,"LERS","medium_airport","Reus Air Base",41.1474,1.16717,233,"EU","ES","ES-CT","Reus","yes","LERS","REU","LERS","","","",""
3,"ES-0001","small_airport","Aeródromo pequeno",41.0,1.0,100,"EU","ES","ES-CT","","no","","","","","","",""
4,"LEXX","heliport","Heliporto",41.0,1.0,100,"EU","ES","ES-CT","","no","LEXX","","LEXX","","","",""
5,"FR-123","medium_airport","Sem ICAO na coluna nova",45.0,5.0,100,"EU","FR","FR-ARA","","yes","","","LFXY","","","",""
6,"US-999","medium_airport","Sem ICAO nenhum",40.0,-75.0,100,"NA","US","US-PA","","no","","","","","","",""
"""


def test_keeps_only_large_and_medium_airports_with_icao():
    airports = {a.icao_code: a for a in parse_airports(CSV.splitlines())}
    assert set(airports) == {"LEBL", "LERS", "LFXY"}
    bcn = airports["LEBL"]
    assert (bcn.iata_code, bcn.country_code) == ("BCN", "ES")
    assert bcn.latitude == pytest.approx(41.2971)
    assert airports["LFXY"].iata_code is None


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="sem banco de teste")
def test_upsert_is_idempotent_and_updates():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, func, select, text
    from sqlalchemy.orm import Session

    from app.airports.ourairports import upsert_airports
    from app.repositories import models as m

    url = os.environ["TEST_DATABASE_URL"]
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE airports CASCADE"))
    airports = parse_airports(CSV.splitlines())
    with Session(engine) as session:
        upsert_airports(session, airports)
        upsert_airports(session, airports)
        assert session.scalar(select(func.count()).select_from(m.Airport)) == 3
        moved = [a.model_copy(update={"name": "Barcelona"}) for a in airports]
        upsert_airports(session, moved)
        bcn = session.scalar(select(m.Airport).where(m.Airport.icao_code == "LEBL"))
        assert bcn.name == "Barcelona"
    engine.dispose()
