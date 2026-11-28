"""Aeroportos usados pelos cenários do simulador (coordenadas aproximadas).

Malha fictícia em torno de Barcelona, hub da Vueling (Q4, Q23).
"""

from app.domain.models import Airport

AIRPORTS: dict[str, Airport] = {
    a.icao_code: a
    for a in [
        Airport(
            icao_code="LEBL",
            iata_code="BCN",
            name="Barcelona/El Prat",
            latitude=41.2971,
            longitude=2.0785,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEMD",
            iata_code="MAD",
            name="Madrid/Barajas",
            latitude=40.4719,
            longitude=-3.5626,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEGE",
            iata_code="GRO",
            name="Girona",
            latitude=41.901,
            longitude=2.7606,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LERS",
            iata_code="REU",
            name="Reus",
            latitude=41.1474,
            longitude=1.1672,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEZG",
            iata_code="ZAZ",
            name="Zaragoza",
            latitude=41.6662,
            longitude=-1.0415,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEBB",
            iata_code="BIO",
            name="Bilbao",
            latitude=43.3011,
            longitude=-2.9106,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEAL",
            iata_code="ALC",
            name="Alicante",
            latitude=38.2822,
            longitude=-0.5582,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEMG",
            iata_code="AGP",
            name="Málaga",
            latitude=36.6749,
            longitude=-4.4991,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEVC",
            iata_code="VLC",
            name="Valência",
            latitude=39.4893,
            longitude=-0.4816,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
        Airport(
            icao_code="LEPA",
            iata_code="PMI",
            name="Palma de Maiorca",
            latitude=39.5517,
            longitude=2.7388,
            country_code="ES",
            timezone="Europe/Madrid",
        ),
    ]
}
