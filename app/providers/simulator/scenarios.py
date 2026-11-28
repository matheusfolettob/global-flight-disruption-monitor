"""Cenários de teste do simulador.

Cobrem os casos exigidos pelo arquivo mestre: rota normal, espera/circuito, desvio
para alternado, retorno à origem, troca de aeroporto candidato e provedor que só
confirma a diversão depois do pouso, mais a parada que segue ao destino (Q7). Voos fictícios
da Vueling (código ICAO VLG) em torno de Barcelona; trajetórias inventadas (Q23).

``expected`` descreve o resultado correto de cada cenário e será usado pelos testes
do motor de detecção.
"""

from app.providers.simulator.scenario import (
    ProviderUpdate as U,
)
from app.providers.simulator.scenario import (
    Scenario,
    Waypoint,
    at_airport,
    between,
    holding,
)

NORMAL = Scenario(
    name="rota_normal",
    description="Madri -> Barcelona sem nenhuma anormalidade.",
    airline_code="VLG",
    flight_number="9100",
    origin_icao="LEMD",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEMD"),
        between(10, "LEMD", "LEBL", 0.15, 16000, 340),
        between(25, "LEMD", "LEBL", 0.50, 30000, 440),
        between(40, "LEMD", "LEBL", 0.85, 9000, 280),
        at_airport(50, "LEBL"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(52, status="landed", actual_arrival_icao="LEBL", actual_arrival_t_min=50),
    ),
    route_fixes=("LEMD", "CASPE", "LEBL"),
    filed_alternates_icao=("LERS",),
    expected={"event": None},
)

HOLDING = Scenario(
    name="espera_e_retoma",
    description="Madri -> Barcelona entra em espera perto de Barcelona e pousa no destino.",
    airline_code="VLG",
    flight_number="9200",
    origin_icao="LEMD",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEMD"),
        between(10, "LEMD", "LEBL", 0.15, 16000, 340),
        between(25, "LEMD", "LEBL", 0.60, 24000, 420),
        *holding(32, "LEBL", laps=3, altitude_ft=12000),
        between(64, "LEMD", "LEBL", 0.97, 5000, 210),
        at_airport(72, "LEBL"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(74, status="landed", actual_arrival_icao="LEBL", actual_arrival_t_min=72),
    ),
    expected={"event": None, "note": "espera isolada não é diversão"},
)

DIVERSION = Scenario(
    name="desvio_para_alternado",
    description=(
        "Madri -> Barcelona se aproxima de Barcelona e desvia para Girona; o provedor sinaliza "
        "durante o voo."
    ),
    airline_code="VLG",
    flight_number="9300",
    origin_icao="LEMD",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEMD"),
        between(10, "LEMD", "LEBL", 0.20, 15000, 330),
        between(25, "LEMD", "LEBL", 0.65, 30000, 440),
        between(35, "LEMD", "LEBL", 0.90, 7000, 250),
        between(42, "LEBL", "LEGE", 0.50, 4000, 200),
        at_airport(50, "LEGE"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(44, diverted=True, reported_destination_icao="LEGE"),
        U(52, status="landed", actual_arrival_icao="LEGE", actual_arrival_t_min=50),
    ),
    filed_alternates_icao=("LEGE",),
    expected={
        "event": "diversion",
        "final_airport": "LEGE",
        "provider_signal_t_min": 44,
        "landing_t_min": 50,
    },
)

RETURN_TO_ORIGIN = Scenario(
    name="retorno_a_origem",
    description="Barcelona -> Málaga volta para Barcelona depois de 20 minutos de voo.",
    airline_code="VLG",
    flight_number="9400",
    origin_icao="LEBL",
    planned_destination_icao="LEMG",
    waypoints=(
        at_airport(0, "LEBL"),
        between(10, "LEBL", "LEMG", 0.10, 18000, 350),
        between(20, "LEBL", "LEMG", 0.22, 32000, 440),
        between(30, "LEBL", "LEMG", 0.12, 18000, 380),
        between(40, "LEBL", "LEMG", 0.03, 4000, 200),
        at_airport(46, "LEBL"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEMG"),
        U(0, status="en_route"),
        U(33, diverted=True, reported_destination_icao="LEBL"),
        U(48, status="landed", actual_arrival_icao="LEBL", actual_arrival_t_min=46),
    ),
    expected={
        "event": "return_to_origin",
        "final_airport": "LEBL",
        "provider_signal_t_min": 33,
        "landing_t_min": 46,
    },
)

CANDIDATE_CHANGE = Scenario(
    name="troca_de_alternado",
    description=(
        "Madri -> Barcelona se afasta de Barcelona rumo a Zaragoza e depois segue para Bilbao. "
        "O aeroporto candidato inferido muda no meio do caminho."
    ),
    airline_code="VLG",
    flight_number="9500",
    origin_icao="LEMD",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEMD"),
        between(15, "LEMD", "LEBL", 0.30, 30000, 450),
        between(40, "LEMD", "LEBL", 0.80, 26000, 440),
        Waypoint(55, 41.40, -0.10, 24000, 420),
        Waypoint(75, 42.40, -1.60, 20000, 400),
        between(90, "LEZG", "LEBB", 0.95, 6000, 230),
        at_airport(98, "LEBB"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(85, diverted=True, reported_destination_icao="LEBB"),
        U(100, status="landed", actual_arrival_icao="LEBB", actual_arrival_t_min=98),
    ),
    expected={
        "event": "diversion",
        "intermediate_candidate": "LEZG",
        "final_airport": "LEBB",
        "provider_signal_t_min": 85,
        "landing_t_min": 98,
    },
)

LATE_CONFIRMATION = Scenario(
    name="confirmacao_tardia",
    description=(
        "Alicante -> Barcelona desvia para Reus; o provedor só marca a diversão 20 minutos "
        "depois do pouso. A inferência por trajetória precisa chegar antes."
    ),
    airline_code="VLG",
    flight_number="9600",
    origin_icao="LEAL",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEAL"),
        between(15, "LEAL", "LEBL", 0.30, 30000, 450),
        between(35, "LEAL", "LEBL", 0.80, 18000, 380),
        between(45, "LEBL", "LERS", 0.55, 7000, 250),
        between(52, "LEBL", "LERS", 0.90, 3000, 180),
        at_airport(56, "LERS"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(58, status="landed"),
        U(76, diverted=True, actual_arrival_icao="LERS", actual_arrival_t_min=56),
    ),
    expected={
        "event": "diversion",
        "final_airport": "LERS",
        "provider_signal_t_min": 76,
        "landing_t_min": 56,
        "note": "o alerta deve fechar em pouso real + 30 min (t=86), não no sinal + 30",
    },
)

TECHNICAL_STOP = Scenario(
    name="parada_e_segue",
    description=(
        "Alicante -> Barcelona pousa em Reus, fica 24 minutos no solo e segue para Barcelona. "
        "O provedor nunca marca diversão. Pela Q7, não conta: o evento é descartado."
    ),
    airline_code="VLG",
    flight_number="9700",
    origin_icao="LEAL",
    planned_destination_icao="LEBL",
    waypoints=(
        at_airport(0, "LEAL"),
        between(15, "LEAL", "LEBL", 0.30, 30000, 450),
        between(35, "LEAL", "LEBL", 0.80, 18000, 380),
        between(45, "LEBL", "LERS", 0.55, 7000, 250),
        between(52, "LEBL", "LERS", 0.90, 3000, 180),
        at_airport(56, "LERS"),
        at_airport(80, "LERS"),
        between(90, "LERS", "LEBL", 0.50, 6000, 250),
        at_airport(100, "LEBL"),
    ),
    provider_updates=(
        U(-30, status="scheduled", diverted=False, reported_destination_icao="LEBL"),
        U(0, status="en_route"),
        U(102, status="landed", actual_arrival_icao="LEBL", actual_arrival_t_min=100),
    ),
    expected={
        "event": "diversion",
        "stop_airport": "LERS",
        "stop_t_min": 56,
        "landing_t_min": 100,
        "note": "pouso fora do plano que depois segue ao destino não conta (Q7)",
    },
)

DEFAULT_SCENARIOS: tuple[Scenario, ...] = (
    NORMAL,
    HOLDING,
    DIVERSION,
    RETURN_TO_ORIGIN,
    CANDIDATE_CHANGE,
    LATE_CONFIRMATION,
    TECHNICAL_STOP,
)
