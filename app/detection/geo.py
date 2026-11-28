"""Funções geográficas usadas pelas regras de detecção."""

import math


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância de grande círculo em milhas náuticas."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Rumo inicial (0 a 360) de um ponto para outro."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return math.degrees(math.atan2(x, y)) % 360


def angle_diff(a: float, b: float) -> float:
    """Menor diferença entre dois rumos, de 0 a 180."""
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d
