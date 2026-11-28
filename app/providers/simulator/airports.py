"""Aeroportos usados pelos cenários do simulador (coordenadas aproximadas)."""

from app.domain.models import Airport

AIRPORTS: dict[str, Airport] = {
    a.icao_code: a
    for a in [
        Airport(
            icao_code="SBGR",
            iata_code="GRU",
            name="São Paulo/Guarulhos",
            latitude=-23.4356,
            longitude=-46.4731,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBSP",
            iata_code="CGH",
            name="São Paulo/Congonhas",
            latitude=-23.6261,
            longitude=-46.6564,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBKP",
            iata_code="VCP",
            name="Campinas/Viracopos",
            latitude=-23.0074,
            longitude=-47.1345,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBRJ",
            iata_code="SDU",
            name="Rio de Janeiro/Santos Dumont",
            latitude=-22.9105,
            longitude=-43.1631,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBGL",
            iata_code="GIG",
            name="Rio de Janeiro/Galeão",
            latitude=-22.8100,
            longitude=-43.2506,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBCF",
            iata_code="CNF",
            name="Belo Horizonte/Confins",
            latitude=-19.6244,
            longitude=-43.9719,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBBR",
            iata_code="BSB",
            name="Brasília",
            latitude=-15.8697,
            longitude=-47.9208,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBPA",
            iata_code="POA",
            name="Porto Alegre/Salgado Filho",
            latitude=-29.9939,
            longitude=-51.1714,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
        Airport(
            icao_code="SBFL",
            iata_code="FLN",
            name="Florianópolis",
            latitude=-27.6703,
            longitude=-48.5525,
            country_code="BR",
            timezone="America/Sao_Paulo",
        ),
    ]
}
