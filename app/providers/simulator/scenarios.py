"""Cenários de teste do simulador.

Cobrem os casos exigidos pelo arquivo mestre: rota normal, espera/circuito, desvio
para alternado, retorno à origem, troca de aeroporto candidato e provedor que só
confirma a diversão depois do pouso. Trajetórias e números de voo são fictícios.

``expected`` descreve o resultado correto de cada cenário e será usado pelos testes
do motor de detecção.
"""

from app.providers.simulator.scenario import (
    ProviderUpdate as U,
)
from app.providers.simulator.scenario import (
    Scenario,
    at_airport,
    between,
    holding,
)

NORMAL = Scenario(
    name="rota_normal",
    description="GRU -> SDU sem nenhuma anormalidade.",
    airline_code="SIM",
    flight_number="100",
    origin_icao="SBGR",
    planned_destination_icao="SBRJ",
    waypoints=(
        at_airport(0, "SBGR"),
        between(10, "SBGR", "SBRJ", 0.15, 16000, 340),
        between(25, "SBGR", "SBRJ", 0.50, 26000, 430),
        between(40, "SBGR", "SBRJ", 0.85, 9000, 280),
        at_airport(50, "SBRJ"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBRJ"),
        U(0, status="en_route"),
        U(52, status="landed", actual_arrival_icao="SBRJ", actual_arrival_t_min=50),
    ),
    route_fixes=("SBGR", "UKBEV", "SBRJ"),
    filed_alternates_icao=("SBGL",),
    expected={"event": None},
)

HOLDING = Scenario(
    name="espera_e_retoma",
    description="GRU -> SDU entra em espera perto do Rio e depois pousa no destino original.",
    airline_code="SIM",
    flight_number="200",
    origin_icao="SBGR",
    planned_destination_icao="SBRJ",
    waypoints=(
        at_airport(0, "SBGR"),
        between(10, "SBGR", "SBRJ", 0.15, 16000, 340),
        between(25, "SBGR", "SBRJ", 0.60, 24000, 420),
        *holding(32, "SBRJ", laps=3, altitude_ft=12000),
        between(64, "SBGR", "SBRJ", 0.92, 5000, 210),
        at_airport(72, "SBRJ"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBRJ"),
        U(0, status="en_route"),
        U(74, status="landed", actual_arrival_icao="SBRJ", actual_arrival_t_min=72),
    ),
    expected={"event": None, "note": "espera isolada não é diversão"},
)

DIVERSION = Scenario(
    name="desvio_para_alternado",
    description="CGH -> SDU se aproxima do Rio, desvia para GIG; provedor sinaliza durante o voo.",
    airline_code="SIM",
    flight_number="300",
    origin_icao="SBSP",
    planned_destination_icao="SBRJ",
    waypoints=(
        at_airport(0, "SBSP"),
        between(10, "SBSP", "SBRJ", 0.20, 15000, 330),
        between(25, "SBSP", "SBRJ", 0.65, 22000, 410),
        between(35, "SBSP", "SBRJ", 0.90, 7000, 250),
        between(42, "SBRJ", "SBGL", 0.50, 4000, 200),
        at_airport(50, "SBGL"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBRJ"),
        U(0, status="en_route"),
        U(44, diverted=True, reported_destination_icao="SBGL"),
        U(52, status="landed", actual_arrival_icao="SBGL", actual_arrival_t_min=50),
    ),
    filed_alternates_icao=("SBGL",),
    expected={
        "event": "diversion",
        "final_airport": "SBGL",
        "provider_signal_t_min": 44,
        "landing_t_min": 50,
    },
)

RETURN_TO_ORIGIN = Scenario(
    name="retorno_a_origem",
    description="GRU -> POA volta para GRU depois de 20 minutos de voo.",
    airline_code="SIM",
    flight_number="400",
    origin_icao="SBGR",
    planned_destination_icao="SBPA",
    waypoints=(
        at_airport(0, "SBGR"),
        between(10, "SBGR", "SBPA", 0.10, 18000, 350),
        between(20, "SBGR", "SBPA", 0.22, 28000, 440),
        between(30, "SBGR", "SBPA", 0.12, 18000, 380),
        between(40, "SBGR", "SBPA", 0.03, 4000, 200),
        at_airport(46, "SBGR"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBPA"),
        U(0, status="en_route"),
        U(33, diverted=True, reported_destination_icao="SBGR"),
        U(48, status="landed", actual_arrival_icao="SBGR", actual_arrival_t_min=46),
    ),
    expected={
        "event": "return_to_origin",
        "final_airport": "SBGR",
        "provider_signal_t_min": 33,
        "landing_t_min": 46,
    },
)

CANDIDATE_CHANGE = Scenario(
    name="troca_de_alternado",
    description=(
        "BSB -> SDU parece seguir para GIG, mas acaba desviando para Confins (CNF). "
        "O aeroporto candidato inferido muda no meio do caminho."
    ),
    airline_code="SIM",
    flight_number="500",
    origin_icao="SBBR",
    planned_destination_icao="SBRJ",
    waypoints=(
        at_airport(0, "SBBR"),
        between(20, "SBBR", "SBRJ", 0.25, 30000, 450),
        between(60, "SBBR", "SBRJ", 0.80, 24000, 440),
        between(75, "SBRJ", "SBGL", 0.0, 9000, 260),
        between(82, "SBRJ", "SBGL", 0.6, 6000, 230),
        between(100, "SBGL", "SBCF", 0.45, 20000, 380),
        between(118, "SBGL", "SBCF", 0.92, 6000, 230),
        at_airport(125, "SBCF"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBRJ"),
        U(0, status="en_route"),
        U(95, diverted=True, reported_destination_icao="SBCF"),
        U(127, status="landed", actual_arrival_icao="SBCF", actual_arrival_t_min=125),
    ),
    expected={
        "event": "diversion",
        "intermediate_candidate": "SBGL",
        "final_airport": "SBCF",
        "provider_signal_t_min": 95,
        "landing_t_min": 125,
    },
)

LATE_CONFIRMATION = Scenario(
    name="confirmacao_tardia",
    description=(
        "FLN -> GRU desvia para Viracopos; o provedor só marca a diversão 20 minutos "
        "depois do pouso. A inferência por trajetória precisa chegar antes."
    ),
    airline_code="SIM",
    flight_number="600",
    origin_icao="SBFL",
    planned_destination_icao="SBGR",
    waypoints=(
        at_airport(0, "SBFL"),
        between(15, "SBFL", "SBGR", 0.30, 30000, 450),
        between(35, "SBFL", "SBGR", 0.80, 18000, 380),
        between(45, "SBGR", "SBKP", 0.55, 7000, 250),
        between(52, "SBGR", "SBKP", 0.90, 3000, 180),
        at_airport(56, "SBKP"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="SBGR"),
        U(0, status="en_route"),
        U(58, status="landed"),
        U(76, diverted=True, actual_arrival_icao="SBKP", actual_arrival_t_min=56),
    ),
    expected={
        "event": "diversion",
        "final_airport": "SBKP",
        "provider_signal_t_min": 76,
        "landing_t_min": 56,
        "note": "o alerta deve fechar em pouso real + 30 min (t=86), não no sinal + 30",
    },
)

DEFAULT_SCENARIOS: tuple[Scenario, ...] = (
    NORMAL,
    HOLDING,
    DIVERSION,
    RETURN_TO_ORIGIN,
    CANDIDATE_CHANGE,
    LATE_CONFIRMATION,
)
