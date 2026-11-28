"""Estrutura de um cenário simulado e funções de geometria.

Um cenário descreve, em minutos a partir da decolagem:
- a trajetória real da aeronave (``waypoints``), interpolada linearmente;
- o que o provedor *informa* ao longo do tempo (``provider_updates``), de forma
  cumulativa. Separar os dois permite simular provedores que sinalizam a diversão
  cedo, tarde (só após o pouso) ou nunca.
"""

import math
from dataclasses import dataclass, field

from app.providers.simulator.airports import AIRPORTS


@dataclass(frozen=True)
class Waypoint:
    t_min: float
    latitude: float
    longitude: float
    altitude_ft: int
    ground_speed_kt: int


@dataclass(frozen=True)
class ProviderUpdate:
    """Mudança no que o provedor informa a partir de ``t_min``.

    Campos não informados mantêm o valor anterior.
    """

    t_min: float
    status: str | None = None
    diverted: bool | None = None
    reported_destination_icao: str | None = None
    actual_arrival_icao: str | None = None
    actual_arrival_t_min: float | None = None


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    airline_code: str
    flight_number: str
    origin_icao: str
    planned_destination_icao: str
    waypoints: tuple[Waypoint, ...]
    provider_updates: tuple[ProviderUpdate, ...]
    departure_offset_min: float = 0
    """Decolagem em relação à âncora do simulador."""
    visible_before_min: float = 30
    """Minutos antes da decolagem em que o voo já aparece no provedor."""
    visible_after_min: float = 60
    """Minutos após o último waypoint em que o voo continua aparecendo."""
    route_fixes: tuple[str, ...] = ()
    filed_alternates_icao: tuple[str, ...] = ()
    expected: dict = field(default_factory=dict)
    """Resultado esperado do cenário, para os testes do motor de detecção."""

    @property
    def external_id(self) -> str:
        return f"SIM-{self.airline_code}{self.flight_number}-{self.name}"

    @property
    def landing_t_min(self) -> float:
        return self.waypoints[-1].t_min


# --- Geometria ------------------------------------------------------------------


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Rumo inicial (graus, 0 a 359) de um ponto para outro."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return int(round(math.degrees(math.atan2(x, y)))) % 360


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância de grande círculo em milhas náuticas."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(a))


# --- Atalhos para montar cenários ---------------------------------------------------


def at_airport(t_min: float, icao: str) -> Waypoint:
    """Aeronave no solo, no aeroporto."""
    a = AIRPORTS[icao]
    return Waypoint(t_min, a.latitude, a.longitude, 0, 0)


def between(
    t_min: float, from_icao: str, to_icao: str, frac: float, altitude_ft: int, speed_kt: int
) -> Waypoint:
    """Ponto a ``frac`` (0 a 1) do caminho entre dois aeroportos."""
    a, b = AIRPORTS[from_icao], AIRPORTS[to_icao]
    lat = a.latitude + (b.latitude - a.latitude) * frac
    lon = a.longitude + (b.longitude - a.longitude) * frac
    return Waypoint(t_min, lat, lon, altitude_ft, speed_kt)


def holding(
    t_start: float, near_icao: str, laps: int, altitude_ft: int, radius_deg: float = 0.12
) -> list[Waypoint]:
    """Circuito de espera: ``laps`` voltas de ~8 min ao redor de um ponto perto do aeroporto."""
    a = AIRPORTS[near_icao]
    center_lat, center_lon = a.latitude - 0.25, a.longitude - 0.25
    points = []
    steps_per_lap = 4
    for i in range(laps * steps_per_lap + 1):
        angle = 2 * math.pi * i / steps_per_lap
        points.append(
            Waypoint(
                t_start + i * 2,
                center_lat + radius_deg * math.cos(angle),
                center_lon + radius_deg * math.sin(angle),
                altitude_ft,
                220,
            )
        )
    return points
