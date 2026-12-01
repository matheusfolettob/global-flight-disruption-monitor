"""The world in cells the size of a Wingbits query (150 nm), so a cell is one query box.

Bands of 2.5° of latitude (150 nm). In each band the number of columns is chosen so a cell
is at most 150 nm wide on its widest edge (the one closer to the equator). Cell ids are
stable strings, ``r{row}c{col}``, so they can be stored and compared over time.
"""

import math
from functools import cache

from app.detection.geo import bearing_deg, destination, distance_nm

CELL_NM = 150
BAND_DEG = CELL_NM / 60  # 2.5°
ROWS = int(180 / BAND_DEG)  # 72


@cache
def columns(row: int) -> int:
    lat0 = -90 + row * BAND_DEG
    lat1 = lat0 + BAND_DEG
    widest = 0.0 if lat0 <= 0 <= lat1 else min(abs(lat0), abs(lat1))
    return max(1, math.ceil(360 * 60 * math.cos(math.radians(widest)) / CELL_NM))


def cell_of(lat: float, lon: float) -> str:
    row = min(ROWS - 1, max(0, int((lat + 90) // BAND_DEG)))
    cols = columns(row)
    col = int(((lon + 180) % 360) // (360 / cols)) % cols
    return f"r{row}c{col}"


def parse(cell: str) -> tuple[int, int]:
    r, c = cell[1:].split("c")
    return int(r), int(c)


def bounds(cell: str) -> tuple[float, float, float, float]:
    """lamin, lomin, lamax, lomax."""
    row, col = parse(cell)
    width = 360 / columns(row)
    lamin = -90 + row * BAND_DEG
    lomin = -180 + col * width
    return lamin, lomin, lamin + BAND_DEG, lomin + width


def center(cell: str) -> tuple[float, float]:
    lamin, lomin, lamax, lomax = bounds(cell)
    return (lamin + lamax) / 2, (lomin + lomax) / 2


def query_box(cell: str) -> dict:
    """The cell as a Wingbits box (``POST /v1/flights``): at most 150 x 150 nm."""
    lamin, lomin, lamax, lomax = bounds(cell)
    la, lo = (lamin + lamax) / 2, (lomin + lomax) / 2
    widest = 0.0 if lamin <= 0 <= lamax else min(abs(lamin), abs(lamax))
    w = (lomax - lomin) * 60 * math.cos(math.radians(widest))
    return {"alias": cell, "by": "box", "la": round(la, 4), "lo": round(lo, 4),
            "w": round(min(w, CELL_NM), 1), "h": float(CELL_NM), "unit": "nm"}  # fmt: skip


def cells_along(lat1: float, lon1: float, lat2: float, lon2: float, step_nm: float = 40):
    """Cells crossed by the great circle between two points (sampled every ``step_nm``)."""
    total = distance_nm(lat1, lon1, lat2, lon2)
    out = {cell_of(lat1, lon1), cell_of(lat2, lon2)}
    if total <= step_nm:
        return out
    lat, lon = lat1, lon1
    for _ in range(int(total // step_nm)):
        heading = bearing_deg(lat, lon, lat2, lon2)
        lat, lon = destination(lat, lon, heading, step_nm)
        out.add(cell_of(lat, lon))
    return out
