"""Adapter do Flightradar24 para o modelo canônico (pacote 5, D1).

O Flightradar24 não tem um aviso explícito de diversão. O sinal vem do destino: o resumo do
voo traz o destino planejado (``dest_icao``) e o destino real (``dest_icao_actual``). Quando
os dois diferem, o motor trata como diversão informada pelo provedor (D9).

Custo: uma chamada de posições ao vivo por ciclo, mais resumos em lotes de 15 voos. Voos que
sumiram da lista ao vivo continuam sendo consultados por algumas horas, para saber onde
pousaram. A trilha completa só é pedida quando o ciclo precisa (ver ``app.alerts.cycle``).
"""

import logging
import re
from datetime import UTC, datetime, timedelta

from app.domain.models import ExternalFlightRef, FlightKey, FlightPosition, FlightSnapshot
from app.providers.base import FlightDataProvider
from app.providers.fr24.client import FR24Client

logger = logging.getLogger(__name__)

FOLLOW_AFTER_LIVE = timedelta(hours=3)
"""Por quanto tempo um voo que saiu da lista ao vivo ainda é consultado no resumo."""

ON_GROUND_MAX_SPEED_KT = 50


def parse_time(value: str | None) -> datetime | None:
    """Horários do FR24 vêm em ISO 8601, às vezes sem fuso: nesse caso são UTC."""
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def flight_number(row: dict, airline: str) -> str | None:
    """Número do voo a partir de ``flight`` (ex.: VY1234) ou do callsign (ex.: VLG1234)."""
    flight = (row.get("flight") or "").upper()
    match = re.match(r"^[A-Z0-9]{2}(\d{1,4}[A-Z]?)$", flight)
    if match:
        return match.group(1)
    callsign = (row.get("callsign") or "").upper()
    if callsign.startswith(airline) and len(callsign) > len(airline):
        return callsign[len(airline) :][:8]
    return None


def position_from(row: dict) -> FlightPosition | None:
    if row.get("lat") is None or row.get("lon") is None or not row.get("timestamp"):
        return None
    alt = row.get("alt")
    speed = row.get("gspeed")
    track = row.get("track")
    return FlightPosition(
        observed_at=parse_time(row["timestamp"]),
        latitude=row["lat"],
        longitude=row["lon"],
        altitude_ft=alt,
        ground_speed_kt=max(speed, 0) if speed is not None else None,
        heading_deg=track % 360 if track is not None else None,
        vertical_rate_fpm=row.get("vspeed"),
        on_ground=(alt is not None and alt <= 0)
        or (speed is not None and speed < ON_GROUND_MAX_SPEED_KT and (alt or 0) < 100),
    )


class Flightradar24Provider(FlightDataProvider):
    code = "flightradar24"
    track_on_demand = True
    """Trilha custa créditos: o ciclo só pede quando há suspeita ou evento aberto."""

    def __init__(self, client: FR24Client, airlines: list[str]):
        self.client = client
        self.airlines = [a.strip().upper() for a in airlines if a.strip()]
        self._last_live: dict[str, datetime] = {}
        """fr24_id -> última vez que o voo apareceu na lista ao vivo."""

    def fetch_snapshots(self, now: datetime) -> list[FlightSnapshot]:
        live = {r["fr24_id"]: r for r in self.client.live_positions(self.airlines)}
        for fr24_id in live:
            self._last_live[fr24_id] = now
        follow = [
            fid
            for fid, seen in self._last_live.items()
            if fid in live or now - seen <= FOLLOW_AFTER_LIVE
        ]
        self._last_live = {fid: self._last_live[fid] for fid in follow}
        summaries = (
            {r["fr24_id"]: r for r in self.client.flight_summaries(follow)} if follow else {}
        )

        snapshots = []
        for fid in follow:
            snapshot = self._snapshot(fid, live.get(fid), summaries.get(fid), now)
            if snapshot is not None:
                snapshots.append(snapshot)
        return snapshots

    def fetch_track(self, external_id: str, now: datetime) -> list[FlightPosition]:
        points = self.client.flight_track(external_id)
        return [p for p in (position_from(row) for row in points) if p and p.observed_at <= now]

    def _snapshot(
        self, fr24_id: str, live: dict | None, summary: dict | None, now: datetime
    ) -> FlightSnapshot | None:
        merged = {**(summary or {}), **(live or {})}
        airline = (merged.get("operating_as") or merged.get("painted_as") or "").upper()
        origin = (merged.get("orig_icao") or "").upper()
        number = flight_number(merged, airline) if airline else None
        if not airline or not origin or not number:
            logger.debug("FR24 %s sem companhia, origem ou número; ignorado", fr24_id)
            return None

        takeoff = parse_time((summary or {}).get("datetime_takeoff"))
        first_seen = parse_time((summary or {}).get("first_seen"))
        operational = (takeoff or first_seen or now).date()
        planned = ((summary or {}).get("dest_icao") or (live or {}).get("dest_icao") or "").upper()
        actual = ((summary or {}).get("dest_icao_actual") or "").upper() or None
        live_dest = ((live or {}).get("dest_icao") or "").upper() or None
        landed_at = parse_time((summary or {}).get("datetime_landed"))
        position = position_from(live) if live else None
        observed = (
            position.observed_at
            if position
            else parse_time((summary or {}).get("last_seen")) or now
        )

        return FlightSnapshot(
            key=FlightKey(
                airline_code=airline,
                flight_number=number,
                operational_date=operational,
                origin_icao=origin,
            ),
            external_ref=ExternalFlightRef(provider=self.code, external_id=fr24_id),
            observed_at=min(observed, now),
            received_at=now,
            planned_destination_icao=planned or None,
            # Destino que o FR24 mostra agora: o real, se já houver, ou o do voo ao vivo.
            reported_destination_icao=actual or live_dest or planned or None,
            provider_status_raw="ended"
            if (summary or {}).get("flight_ended")
            else "live"
            if live
            else None,
            provider_reports_diversion=None,  # o FR24 não tem esse aviso
            actual_departure_at=takeoff,
            estimated_arrival_at=parse_time((live or {}).get("eta")),
            actual_arrival_at=landed_at,
            actual_arrival_icao=actual if landed_at else None,
            position=position,
        )
