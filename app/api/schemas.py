"""Formato das respostas da API do painel. Horários em UTC (D23)."""

import uuid
from datetime import date, datetime

from pydantic import BaseModel


class AirportOut(BaseModel):
    icao: str
    iata: str | None
    name: str
    latitude: float
    longitude: float


class PositionOut(BaseModel):
    observed_at: datetime
    latitude: float
    longitude: float
    altitude_ft: int | None
    on_ground: bool | None


class Summary(BaseModel):
    flights_tracked: int
    """Voos que o último ciclo recebeu do provedor (contador do painel, Q20)."""
    active_alerts: int
    last_cycle_at: datetime | None
    last_cycle_status: str | None


class AlertItem(BaseModel):
    id: uuid.UUID
    status: str
    airline_code: str
    flight_number: str
    operational_date: date
    event_type: str
    state: str
    origin: AirportOut
    planned_destination: AirportOut | None
    candidate_airport: AirportOut | None
    candidate_confirmed: bool
    """Falso quando o aeroporto é só estimado pela trajetória: nunca exibir como confirmado."""
    confidence: float | None
    confidence_band: str | None
    actual_landing_airport: AirportOut | None
    actual_landing_at: datetime | None
    detected_at: datetime
    opened_at: datetime
    closes_at: datetime | None
    closed_at: datetime | None
    closure_reason: str | None
    last_data_at: datetime | None
    """Último dado recebido do voo; o painel mostra 'atualizado há X min' (Q18)."""
    position: PositionOut | None


class StateChangeOut(BaseModel):
    changed_at: datetime
    from_state: str | None
    to_state: str
    candidate_icao: str | None
    candidate_confirmed: bool
    confidence: float | None
    reason: str


class EvidenceOut(BaseModel):
    kind: str
    source: str
    observed_at: datetime
    airport_icao: str | None
    description: str


class AlertDetail(AlertItem):
    track: list[PositionOut]
    timeline: list[StateChangeOut]
    evidence: list[EvidenceOut]
