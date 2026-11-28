"""Motor de detecção de diversões.

Função pura: recebe o snapshot mais recente do provedor, as posições recentes do
voo, o cadastro de aeroportos e o evento atual (se existir), e devolve o evento
atualizado. Não acessa banco nem rede; persistência e alertas ficam no ciclo de
alertas (``app.alerts``).

Ordem das regras (cada uma pode só *subir* o estado, nunca regredir):

1. Sinal explícito do provedor (flag de diversão ou destino informado diferente do
   planejado) -> ``confirmed``, aeroporto ``observed``.
2. Trajetória se afastando do destino planejado e alinhada com outro aeroporto ->
   ``possible``, aeroporto ``inferred`` com confiança.
3. Aeronave no solo junto a outro aeroporto (pela trajetória) -> reforça ``possible``;
   não vira pouso, porque o horário real do pouso vem só do provedor (D15).
4. Pouso informado pelo provedor fora do destino planejado -> ``landed`` (D9).
5. Pouso no destino planejado de um evento só inferido -> ``closed`` (descartado).
6. Janela pós-pouso esgotada (horário REAL do pouso + N min) -> ``closed``.
7. Sem pouso informado, N min após o último dado -> ``closed`` (``expire_stale``, D16).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from app.detection.config import DetectionConfig
from app.detection.geo import angle_diff, bearing_deg, distance_nm
from app.domain.enums import ClosureReason, EventState, EventType, EvidenceKind, ValueSource
from app.domain.models import (
    Airport,
    Evidence,
    FlightEvent,
    FlightPosition,
    FlightSnapshot,
    alert_closes_at,
    can_transition,
)

DEFAULT_CONFIG = DetectionConfig()


@dataclass(frozen=True)
class DetectionResult:
    event: FlightEvent | None
    changed: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _Candidate:
    icao: str
    source: ValueSource
    confidence: float
    evidence: Evidence


@dataclass(frozen=True)
class _Landing:
    icao: str
    at: datetime
    source: ValueSource
    evidence: Evidence


def evaluate(
    snapshot: FlightSnapshot,
    track: list[FlightPosition],
    airports: dict[str, Airport],
    current: FlightEvent | None,
    now: datetime,
    post_landing_window_minutes: int,
    config: DetectionConfig = DEFAULT_CONFIG,
) -> DetectionResult:
    if current is not None and current.state == EventState.CLOSED:
        return DetectionResult(current, changed=False)

    origin = snapshot.key.origin_icao
    planned = snapshot.planned_destination_icao or (
        current.planned_destination_icao if current else None
    )
    track = sorted(track, key=lambda p: p.observed_at)

    observed = _provider_candidate(snapshot, planned, airports)
    inferred = None if observed else _trajectory_candidate(track, airports, origin, planned, config)
    landing = _reported_landing(snapshot, airports)  # D15: pouso e horário real só do provedor
    ground = _ground_contact(track, airports, config)

    event = current
    reasons: list[str] = []

    # Pouso no destino planejado: descarta a hipótese só inferida (D13, regra simples) e
    # também a parada fora do plano que depois seguiu ao destino, sem sinal do provedor (Q7).
    landed_at_planned = (landing and landing.icao == planned) or (ground and ground.icao == planned)
    if landed_at_planned:
        evidence = (landing or ground).evidence
        if event and _dismissable(event):
            event = _update(
                event,
                state=EventState.CLOSED,
                closed_at=now,
                closure_reason=ClosureReason.DISMISSED,
                evidence=(*event.evidence, evidence),
            )
            reasons.append(
                f"landed at the planned destination {_code(planned, airports)}; event dismissed"
            )
            return DetectionResult(event, changed=True, reasons=tuple(reasons))
        if event is None or event.state not in (EventState.CONFIRMED, EventState.LANDED):
            return DetectionResult(event, changed=False)

    # D9: pouso observado pela trajetória em outro aeroporto também confirma a diversão.
    # O aeroporto vem de posições observadas; o horário real do pouso continua só do
    # provedor (D15), então o evento fica 'confirmed', não 'landed'.
    on_ground = None
    if ground and ground.icao != planned:
        on_ground = _Candidate(ground.icao, ValueSource.OBSERVED, 1.0, ground.evidence)
    candidate = observed or on_ground or inferred

    if candidate is not None:
        event, why = _apply_candidate(event, candidate, snapshot, origin, planned, now, airports)
        reasons.extend(why)

    if (
        event is not None
        and landing
        and landing.icao != planned
        and can_transition(event.state, EventState.LANDED)
    ):
        event = _update(
            event,
            state=EventState.LANDED,
            actual_landing_icao=landing.icao,
            actual_landing_at=landing.at,
            actual_landing_source=ValueSource.OBSERVED,
            evidence=_add_evidence(event.evidence, landing.evidence),
        )
        reasons.append(f"landed at {_code(landing.icao, airports)} at {landing.at.isoformat()}")

    if (
        event is not None
        and event.state == EventState.LANDED
        and event.actual_landing_at is not None
        and now >= alert_closes_at(event.actual_landing_at, post_landing_window_minutes)
    ):
        event = _update(
            event,
            state=EventState.CLOSED,
            closed_at=alert_closes_at(event.actual_landing_at, post_landing_window_minutes),
            closure_reason=ClosureReason.POST_LANDING_WINDOW_ELAPSED,
        )
        reasons.append("post-landing window elapsed")

    return DetectionResult(event, changed=event != current, reasons=tuple(reasons))


# --- Regras -------------------------------------------------------------------------


def _provider_candidate(
    snapshot: FlightSnapshot, planned: str | None, airports: dict[str, Airport]
) -> _Candidate | None:
    reported = snapshot.reported_destination_icao
    arrival = snapshot.actual_arrival_icao
    when = snapshot.observed_at
    if snapshot.provider_reports_diversion:
        icao = reported if reported and reported != planned else arrival
        if icao and icao != planned:
            return _Candidate(
                icao,
                ValueSource.OBSERVED,
                1.0,
                Evidence(
                    kind=EvidenceKind.PROVIDER_DIVERSION_STATUS,
                    source=ValueSource.OBSERVED,
                    observed_at=when,
                    description=f"Provider reports a diversion to {_code(icao, airports)}",
                    airport_icao=icao,
                    details={"provider_status_raw": snapshot.provider_status_raw},
                ),
            )
    for icao in (reported, arrival):
        if icao and planned and icao != planned:
            return _Candidate(
                icao,
                ValueSource.OBSERVED,
                1.0,
                Evidence(
                    kind=EvidenceKind.PROVIDER_DESTINATION_CHANGE,
                    source=ValueSource.OBSERVED,
                    observed_at=when,
                    description=(
                        f"Provider reports destination {_code(icao, airports)} "
                        f"(planned: {_code(planned, airports)})"
                    ),
                    airport_icao=icao,
                ),
            )
    return None


def _trajectory_candidate(
    track: list[FlightPosition],
    airports: dict[str, Airport],
    origin: str,
    planned: str | None,
    config: DetectionConfig,
) -> _Candidate | None:
    if not track or planned not in airports:
        return None
    last = track[-1]
    if last.on_ground:
        return None
    window_start = last.observed_at - timedelta(minutes=config.trend_window_minutes)
    window = [p for p in track if p.observed_at >= window_start and not p.on_ground]
    if len(window) < 3:
        return None

    dest = airports[planned]
    dists = [distance_nm(p.latitude, p.longitude, dest.latitude, dest.longitude) for p in window]
    receding = all(b > a for a, b in zip(dists, dists[1:], strict=False))
    if not receding or dists[-1] - dists[0] < config.min_receding_nm:
        return None
    if origin in airports:
        o = airports[origin]
        if (
            distance_nm(last.latitude, last.longitude, o.latitude, o.longitude)
            < (config.min_distance_from_origin_nm)
            and len(track) <= config.trend_window_minutes * 2
        ):
            return None

    first = window[0]
    heading = bearing_deg(first.latitude, first.longitude, last.latitude, last.longitude)
    best: tuple[float, Airport, float] | None = None
    for airport in airports.values():
        if airport.icao_code == planned:
            continue
        d_now = distance_nm(last.latitude, last.longitude, airport.latitude, airport.longitude)
        d_then = distance_nm(first.latitude, first.longitude, airport.latitude, airport.longitude)
        if d_now > config.candidate_max_distance_nm or d_now >= d_then:
            continue
        offset = angle_diff(
            heading, bearing_deg(last.latitude, last.longitude, airport.latitude, airport.longitude)
        )
        if offset > config.candidate_max_bearing_offset_deg:
            continue
        score = offset + d_now / 20  # alinhamento pesa mais que proximidade
        if best is None or score < best[0]:
            best = (score, airport, offset)
    if best is None:
        return None

    _, airport, offset = best
    receded = dists[-1] - dists[0]
    confidence = min(
        config.max_inferred_confidence,
        config.base_inferred_confidence
        + 0.02 * receded
        + 0.1 * (1 - offset / config.candidate_max_bearing_offset_deg),
    )
    return _Candidate(
        airport.icao_code,
        ValueSource.INFERRED,
        round(confidence, 3),
        Evidence(
            kind=EvidenceKind.TRAJECTORY_HEADING,
            source=ValueSource.INFERRED,
            observed_at=last.observed_at,
            description=(
                f"Moved {receded:.0f} nm away from {_code(planned, airports)} in "
                f"{config.trend_window_minutes} min, heading lined up with "
                f"{_code(airport.icao_code, airports)} ({offset:.0f}° off)"
            ),
            airport_icao=airport.icao_code,
            details={"receded_nm": round(receded, 1), "bearing_offset_deg": round(offset, 1)},
        ),
    )


def _reported_landing(snapshot: FlightSnapshot, airports: dict[str, Airport]) -> _Landing | None:
    """Pouso informado pelo provedor (única fonte aceita para o horário real, D15)."""
    if not (snapshot.actual_arrival_icao and snapshot.actual_arrival_at):
        return None
    return _Landing(
        snapshot.actual_arrival_icao,
        snapshot.actual_arrival_at,
        ValueSource.OBSERVED,
        Evidence(
            kind=EvidenceKind.LANDING_REPORTED,
            source=ValueSource.OBSERVED,
            observed_at=snapshot.observed_at,
            description=(
                f"Provider reports landing at {_code(snapshot.actual_arrival_icao, airports)}"
            ),
            airport_icao=snapshot.actual_arrival_icao,
        ),
    )


def _dismissable(event: FlightEvent) -> bool:
    """Evento que um pouso no destino planejado desfaz.

    Hipótese só inferida (D13) ou diversão confirmada só pelo pouso observado, sem sinal
    do provedor: se o voo chegou ao destino planejado, foi uma parada que não conta (Q7).
    """
    if event.state not in (EventState.POSSIBLE, EventState.CONFIRMED):
        return False
    if event.candidate_airport_source == ValueSource.INFERRED:
        return True
    return event.provider_signal_observed_at is None


def _ground_contact(
    track: list[FlightPosition], airports: dict[str, Airport], config: DetectionConfig
) -> _Landing | None:
    """Aeronave no solo junto a um aeroporto, segundo as posições observadas (D9)."""
    if not track or not track[-1].on_ground:
        return None
    touchdown = track[-1]
    for p in reversed(track):
        if not p.on_ground:
            break
        touchdown = p
    if touchdown is track[0]:
        return None  # nunca esteve em voo na trilha disponível
    for airport in airports.values():
        gap = distance_nm(
            touchdown.latitude, touchdown.longitude, airport.latitude, airport.longitude
        )
        if gap <= config.landing_radius_nm:
            return _Landing(
                airport.icao_code,
                touchdown.observed_at,
                ValueSource.OBSERVED,
                Evidence(
                    kind=EvidenceKind.APPROACH_TO_AIRPORT,
                    source=ValueSource.OBSERVED,
                    observed_at=touchdown.observed_at,
                    description=(
                        f"Aircraft on the ground at {_code(airport.icao_code, airports)} per the "
                        "positions (actual landing time awaits the provider)"
                    ),
                    airport_icao=airport.icao_code,
                ),
            )
    return None


def expire_stale(
    event: FlightEvent, last_data_at: datetime, now: datetime, timeout_minutes: int
) -> DetectionResult:
    """Encerra um evento sem pouso informado depois de ``timeout_minutes`` sem dados (D16).

    Eventos em ``landed`` seguem a janela pós-pouso e não passam por aqui.
    """
    if event.state not in (EventState.POSSIBLE, EventState.CONFIRMED):
        return DetectionResult(event, changed=False)
    deadline = last_data_at + timedelta(minutes=timeout_minutes)
    if now < deadline:
        return DetectionResult(event, changed=False)
    closed = _update(
        event,
        state=EventState.CLOSED,
        closed_at=deadline,
        closure_reason=ClosureReason.NO_LANDING_REPORTED,
    )
    return DetectionResult(
        closed,
        changed=True,
        reasons=(f"no landing reported {timeout_minutes} min after the last data",),
    )


# --- Aplicação ao evento -----------------------------------------------------------


def _apply_candidate(
    event: FlightEvent | None,
    candidate: _Candidate,
    snapshot: FlightSnapshot,
    origin: str,
    planned: str | None,
    now: datetime,
    airports: dict[str, Airport],
) -> tuple[FlightEvent, list[str]]:
    event_type = EventType.RETURN_TO_ORIGIN if candidate.icao == origin else EventType.DIVERSION
    target_state = (
        EventState.CONFIRMED if candidate.source == ValueSource.OBSERVED else EventState.POSSIBLE
    )
    is_provider_signal = candidate.evidence.kind in (
        EvidenceKind.PROVIDER_DIVERSION_STATUS,
        EvidenceKind.PROVIDER_DESTINATION_CHANGE,
    )

    if event is None:
        event = FlightEvent(
            flight_key=snapshot.key,
            type=event_type,
            state=target_state,
            planned_destination_icao=planned,
            candidate_airport_icao=candidate.icao,
            candidate_airport_source=candidate.source,
            confidence=Decimal(str(candidate.confidence)),
            detected_at=now,
            confirmed_at=now if target_state == EventState.CONFIRMED else None,
            provider_signal_observed_at=snapshot.observed_at if is_provider_signal else None,
            provider_signal_received_at=snapshot.received_at if is_provider_signal else None,
            evidence=(candidate.evidence,),
        )
        label = "confirmed" if target_state == EventState.CONFIRMED else "possible"
        where = _code(candidate.icao, airports)
        return event, [f"{label} diversion: candidate {where} ({candidate.source})"]

    updates: dict = {}
    reasons: list[str] = []
    # Um candidato inferido nunca substitui um informado pelo provedor.
    if not (
        candidate.source == ValueSource.INFERRED
        and event.candidate_airport_source == ValueSource.OBSERVED
    ):
        if candidate.icao != event.candidate_airport_icao:
            reasons.append(
                f"candidate changed from {_code(event.candidate_airport_icao, airports)} "
                f"to {_code(candidate.icao, airports)}"
            )
        updates.update(
            candidate_airport_icao=candidate.icao,
            candidate_airport_source=candidate.source,
            confidence=Decimal(str(candidate.confidence)),
            type=event_type,
        )
    if can_transition(event.state, target_state):
        updates.update(state=target_state)
    if target_state == EventState.CONFIRMED and event.confirmed_at is None:
        # Também vale quando a confirmação chega depois do pouso (estado já 'landed').
        updates.update(confirmed_at=now)
        reasons.append("diversion confirmed")
    if is_provider_signal and event.provider_signal_observed_at is None:
        updates.update(
            provider_signal_observed_at=snapshot.observed_at,
            provider_signal_received_at=snapshot.received_at,
        )
    new_evidence = _add_evidence(event.evidence, candidate.evidence)
    if new_evidence != event.evidence:
        updates.update(evidence=new_evidence)
    return (_update(event, **updates) if updates else event), reasons


def _code(icao: str | None, airports: dict[str, Airport]) -> str:
    """Code shown to people: IATA (BCN), with ICAO only when the airport has no IATA."""
    if icao is None:
        return "?"
    airport = airports.get(icao)
    return airport.iata_code if airport and airport.iata_code else icao


def _add_evidence(existing: tuple[Evidence, ...], new: Evidence) -> tuple[Evidence, ...]:
    """Evita repetir a mesma evidência a cada ciclo (mesmo tipo e aeroporto)."""
    if any(e.kind == new.kind and e.airport_icao == new.airport_icao for e in existing):
        return existing
    return (*existing, new)


def _update(event: FlightEvent, **changes) -> FlightEvent:
    """Cria uma nova versão validada do evento."""
    return FlightEvent.model_validate({**event.model_dump(), **changes})
