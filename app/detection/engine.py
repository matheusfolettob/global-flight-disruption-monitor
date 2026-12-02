"""Diversion rules.

``evaluate`` looks at one flight and answers three questions, in this order:

1. Is it heading somewhere other than its planned destination?
   - a provider said so (FR24 actual destination differs from the planned one)
     -> **confirmed**, airport from the provider;
   - the aircraft is on the ground at another airport -> **confirmed**, airport observed;
   - the trajectory moves away from the planned destination and lines up with another
     airport -> **possible**, airport *estimated*, with a confidence;
   - it circles near the planned destination, stays airborne there for 15+ minutes, or goes
     around -> **possible** (kind ``holding``, no airport yet): the providers are asked every
     10 minutes from then on, so a change of destination shows up as soon as FR24 has it
     (2026-12-02: VY1200 circled over Logrono before going to Bilbao and was flagged only
     when it left).
2. Did it land? A provider gives the landing airport and time, or the aircraft is seen on the
   ground at the alert's airport (time = that sighting) -> **landed**. Until then the
   providers are asked again, even after they confirmed the diversion: on 2026-12-02 VY1200's
   alert, confirmed by FR24, stayed open for 3 hours after the landing because nobody asked.
3. Is it over? 30 min after the landing -> closed; 3 h without data -> closed
   (``expire``); landing at the planned destination of an event no provider confirmed ->
   dismissed (a stop that continues to the destination does not count).

States only move forward. An estimated airport never replaces one a provider reported or one
the aircraft was seen at. Running ``evaluate`` again with the same input changes nothing.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from app.detection.config import DetectionConfig
from app.detection.geo import angle_diff, bearing_deg, distance_nm
from app.detection.models import Basis, Closure, Event, Evidence, Kind, State, can_move
from app.sources.models import AircraftState, Airport, Route

DEFAULT = DetectionConfig()
STRENGTH = {Basis.INFERRED: 0, Basis.OBSERVED: 1, Basis.PROVIDER: 2}


@dataclass(frozen=True)
class Candidate:
    icao: str
    basis: Basis
    confidence: float
    evidence: Evidence


@dataclass(frozen=True)
class Decision:
    event: Event | None
    changed: bool
    reasons: tuple[str, ...] = ()
    ask_providers: bool = False
    """True when a provider call is worth making: an open alert not known to have landed
    (to confirm it, then to learn the landing), or an emergency squawk."""


@dataclass(frozen=True)
class ProviderNews:
    """What the confirmation flow found, reduced to what the rules need."""

    diverted_to: str | None = None
    diverted_source: str | None = None
    landed_icao: str | None = None
    landed_at: datetime | None = None
    at: datetime | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_confirmation(cls, result) -> "ProviderNews":
        """Accepts ``app.pipeline.confirm.ConfirmationResult`` (or None)."""
        if result is None:
            return cls()
        diverted = next(
            (s for s in result.signals if s.kind == "diverted_to" and s.airport_icao),
            None,
        )
        landed = next((s for s in result.signals if s.kind == "landed" and s.airport_icao), None)
        return cls(
            diverted_to=diverted.airport_icao if diverted else None,
            diverted_source=diverted.source if diverted else None,
            landed_icao=landed.airport_icao if landed else None,
            landed_at=landed.at if landed else None,
            at=(diverted.at if diverted else None) or (landed.at if landed else None),
            notes=tuple(f"{s.source}:{s.kind}" for s in result.signals),
        )


def _name(icao: str | None, airports: dict[str, Airport]) -> str:
    """IATA on screen when known, ICAO otherwise."""
    if not icao:
        return "?"
    a = airports.get(icao)
    return (a.iata if a and a.iata else None) or icao


# --- signals ---------------------------------------------------------------------------


def provider_candidate(news: ProviderNews, planned: str | None, now: datetime, airports):
    if not news.diverted_to or news.diverted_to == planned:
        return None
    return Candidate(
        news.diverted_to,
        Basis.PROVIDER,
        1.0,
        Evidence(
            "provider_diverted",
            news.at or now,
            f"{news.diverted_source} reports {_name(news.diverted_to, airports)} "
            f"(planned {_name(planned, airports)})",
            news.diverted_to,
            news.diverted_source,
        ),
    )


def ground_airport(track: list[AircraftState], airports, cfg: DetectionConfig) -> str | None:
    """Airport the aircraft is on the ground at, from its latest position."""
    if not track or not track[-1].on_ground:
        return None
    last = track[-1]
    best = None
    for icao, a in airports.items():
        if a.latitude is None:
            continue
        d = distance_nm(last.latitude, last.longitude, a.latitude, a.longitude)
        if d <= cfg.ground_radius_nm and (best is None or d < best[0]):
            best = (d, icao)
    return best[1] if best else None


def trajectory_candidate(
    track: list[AircraftState], route: Route, airports, cfg: DetectionConfig
) -> Candidate | None:
    planned = route.destination.icao
    dest = airports.get(planned)
    if not track or dest is None or track[-1].on_ground:
        return None
    last = track[-1]
    start = last.observed_at - timedelta(minutes=cfg.trend_window_minutes)
    window = [p for p in track if p.observed_at >= start and not p.on_ground]
    if len(window) < cfg.min_trend_points:
        return None
    dists = [distance_nm(p.latitude, p.longitude, dest.latitude, dest.longitude) for p in window]
    growth = dists[-1] - dists[0]
    if not all(b > a for a, b in zip(dists, dists[1:], strict=False)):
        return None
    if growth < cfg.min_receding_nm:
        return None
    origin = airports.get(route.origin.icao)
    if origin is not None:
        from_origin = distance_nm(last.latitude, last.longitude, origin.latitude, origin.longitude)
        first_from_origin = distance_nm(
            window[0].latitude, window[0].longitude, origin.latitude, origin.longitude
        )
        # Still climbing out (moving away from the origin, close to it): a departure, not a turn.
        if from_origin < cfg.min_distance_from_origin_nm and from_origin > first_from_origin:
            return None

    first = window[0]
    heading = bearing_deg(first.latitude, first.longitude, last.latitude, last.longitude)
    best = None
    for icao, a in airports.items():
        if icao == planned or a.latitude is None:
            continue
        d_now = distance_nm(last.latitude, last.longitude, a.latitude, a.longitude)
        d_then = distance_nm(first.latitude, first.longitude, a.latitude, a.longitude)
        if d_now > cfg.candidate_max_distance_nm or d_now >= d_then:
            continue
        offset = angle_diff(heading, bearing_deg(last.latitude, last.longitude, a.latitude,
                                                 a.longitude))  # fmt: skip
        if offset > cfg.candidate_max_bearing_offset_deg:
            continue
        score = offset + d_now / 20  # alignment weighs more than proximity
        if best is None or score < best[0]:
            best = (score, icao, offset, d_now)
    if best is None:
        return None
    _, icao, offset, d_now = best
    alignment = 1 - offset / cfg.candidate_max_bearing_offset_deg
    confidence = min(
        cfg.max_inferred_confidence,
        cfg.base_confidence + min(growth / 40, 0.2) + 0.15 * alignment,
    )
    return Candidate(
        icao,
        Basis.INFERRED,
        round(confidence, 2),
        Evidence(
            "receding",
            last.observed_at,
            f"Moving away from {_name(planned, airports)} (+{growth:.0f} nm in "
            f"{cfg.trend_window_minutes} min), heading for {_name(icao, airports)} "
            f"({d_now:.0f} nm, {offset:.0f}° off track)",
            icao,
            last.source,
        ),
    )


def holding_evidence(
    track: list[AircraftState], route: Route, airports, cfg: DetectionConfig
) -> tuple[Evidence, float] | None:
    """Circling, a long stay or a go-around near the planned destination, with a confidence."""
    dest = airports.get(route.destination.icao)
    if not track or dest is None or dest.latitude is None or track[-1].on_ground:
        return None
    last = track[-1]
    where = _name(dest.icao, airports)

    def dist(p):
        return distance_nm(p.latitude, p.longitude, dest.latitude, dest.longitude)

    near = []  # the latest airborne positions near the destination, without a gap
    for p in reversed(track):
        if p.on_ground or dist(p) > cfg.holding_radius_nm:
            break
        near.append(p)
    near.reverse()
    if not near:
        return None

    low = [p for p in near if p.altitude_ft is not None and dist(p) <= cfg.go_around_nm
           and p.altitude_ft <= cfg.go_around_low_ft]  # fmt: skip
    if low and last.altitude_ft is not None and last.observed_at > low[0].observed_at:
        bottom = min(p.altitude_ft for p in low)
        if last.altitude_ft - bottom >= cfg.go_around_climb_ft:
            return Evidence("go_around", last.observed_at,
                            f"Go-around at {where}: down to {bottom} ft, climbing again "
                            f"({last.altitude_ft} ft)", None, last.source), \
                cfg.go_around_confidence  # fmt: skip

    start = last.observed_at - timedelta(minutes=cfg.holding_window_minutes)
    window = [p for p in near if p.observed_at >= start]
    if len(window) >= cfg.min_trend_points:
        turned, heading = 0.0, None
        for a, b in zip(window, window[1:], strict=False):
            if distance_nm(a.latitude, a.longitude, b.latitude, b.longitude) < 0.5:
                continue
            brg = bearing_deg(a.latitude, a.longitude, b.latitude, b.longitude)
            if heading is not None:
                turned += angle_diff(heading, brg)
            heading = brg
        closer = dist(window[0]) - dist(last)
        if turned >= cfg.holding_turn_deg and closer < cfg.holding_closer_nm:
            minutes = (last.observed_at - window[0].observed_at).total_seconds() / 60
            return Evidence("holding", last.observed_at,
                            f"Circling near {where}: turned {turned:.0f}° in {minutes:.0f} min, "
                            f"{dist(last):.0f} nm out", None, last.source), \
                cfg.holding_confidence  # fmt: skip

    stayed = last.observed_at - near[0].observed_at
    if stayed >= timedelta(minutes=cfg.holding_stay_minutes):
        return Evidence("holding", last.observed_at,
                        f"Airborne near {where} for {stayed.total_seconds() / 60:.0f} min "
                        f"({dist(last):.0f} nm out)", None, last.source), \
            cfg.holding_confidence  # fmt: skip
    return None


# --- rules -----------------------------------------------------------------------------


def _open(route: Route, cand: Candidate, last: AircraftState | None, now: datetime) -> Event:
    state = State.POSSIBLE if cand.basis == Basis.INFERRED else State.CONFIRMED
    return Event(
        callsign=route.callsign,
        origin_icao=route.origin.icao,
        planned_destination_icao=route.destination.icao,
        state=state,
        kind=Kind.RETURN_TO_ORIGIN if cand.icao == route.origin.icao else Kind.DIVERSION,
        opened_at=now,
        last_data_at=last.observed_at if last else now,
        airport_icao=cand.icao,
        basis=cand.basis,
        confidence=cand.confidence,
        flight_number=route.flight_number,
        icao24=last.icao24 if last else None,
        confirmed_at=now if state == State.CONFIRMED else None,
        evidence=(cand.evidence,),
    )


def _apply(event: Event, cand: Candidate, route: Route, now: datetime) -> Event:
    stronger = STRENGTH[cand.basis] > STRENGTH[event.basis]
    same_level_new_airport = cand.basis == event.basis and cand.icao != event.airport_icao
    if stronger or (same_level_new_airport and event.state in (State.POSSIBLE, State.CONFIRMED)):
        event = replace(
            event,
            airport_icao=cand.icao,
            basis=cand.basis,
            kind=Kind.RETURN_TO_ORIGIN if cand.icao == route.origin.icao else Kind.DIVERSION,
            confidence=max(cand.confidence, event.confidence)
            if cand.basis != Basis.INFERRED
            else cand.confidence,
        )
    elif cand.icao == event.airport_icao and cand.confidence > event.confidence:
        event = replace(event, confidence=cand.confidence)
    if cand.basis != Basis.INFERRED and can_move(event.state, State.CONFIRMED):
        event = replace(event, state=State.CONFIRMED, confirmed_at=now)
    return event.with_evidence(cand.evidence)


def evaluate(
    route: Route,
    track: list[AircraftState],
    airports: dict[str, Airport],
    current: Event | None,
    now: datetime,
    news: ProviderNews | None = None,
    cfg: DetectionConfig = DEFAULT,
) -> Decision:
    if current is not None and current.state == State.CLOSED:
        return Decision(current, changed=False)
    news = news or ProviderNews()
    track = sorted(track, key=lambda s: s.observed_at)
    last = track[-1] if track else None
    planned = route.destination.icao
    event = current
    reasons: list[str] = []

    if event is not None and last is not None and last.observed_at > event.last_data_at:
        event = replace(event, last_data_at=last.observed_at, icao24=event.icao24 or last.icao24)

    ground = ground_airport(track, airports, cfg)
    if ground and ground == route.origin.icao and not any(not p.on_ground for p in track):
        ground = None  # still at the gate before departure
    landed_at_planned = (news.landed_icao and news.landed_icao == planned) or ground == planned
    if landed_at_planned:
        if (
            event is not None
            and not event.provider_confirmed
            and event.state
            in (
                State.POSSIBLE,
                State.CONFIRMED,
            )
        ):
            where = _name(planned, airports)
            event = replace(event, state=State.CLOSED, closed_at=now, closure=Closure.DISMISSED)
            event = event.with_evidence(
                Evidence("landed_at_planned", news.landed_at or now, f"Landed at {where}", planned)
            )
            reasons.append(f"landed at the planned destination {where}: dismissed")
        if event is None or event.state not in (State.CONFIRMED, State.LANDED):
            return Decision(event, event != current, tuple(reasons))

    candidate = provider_candidate(news, planned, now, airports)
    if candidate is None and ground and ground != planned:
        candidate = Candidate(
            ground,
            Basis.OBSERVED,
            0.95,
            Evidence(
                "ground_contact",
                last.observed_at,
                f"On the ground at {_name(ground, airports)}",
                ground,
                last.source,
            ),  # fmt: skip
        )
    if candidate is None:
        candidate = trajectory_candidate(track, route, airports, cfg)

    if candidate is None and (event is None or event.state == State.POSSIBLE):
        holding = holding_evidence(track, route, airports, cfg)
        if holding is not None and event is None:
            found, confidence = holding
            event = Event(
                callsign=route.callsign,
                origin_icao=route.origin.icao,
                planned_destination_icao=planned,
                state=State.POSSIBLE,
                kind=Kind.HOLDING,
                opened_at=now,
                last_data_at=last.observed_at,
                basis=Basis.INFERRED,
                confidence=confidence,
                flight_number=route.flight_number,
                icao24=last.icao24,
                evidence=(found,),
            )
            reasons.append(f"opened possible: {found.description}")
        elif holding is not None:
            event = event.with_evidence(holding[0])

    if candidate is not None:
        if event is None:
            event = _open(route, candidate, last, now)
            reasons.append(f"opened {event.state}: {candidate.evidence.description}")
        else:
            before = event
            event = _apply(event, candidate, route, now)
            if event.airport_icao != before.airport_icao or event.state != before.state:
                reasons.append(f"{event.state} at {_name(event.airport_icao, airports)}")

    if (
        event is not None
        and not news.landed_icao
        and ground
        and ground == event.airport_icao
        and can_move(event.state, State.LANDED)
    ):
        event = replace(
            event,
            state=State.LANDED,
            landed_icao=ground,
            landed_at=last.observed_at,
            confirmed_at=event.confirmed_at or now,
        )
        reasons.append(f"seen on the ground at {_name(ground, airports)}: landed")

    if (
        event is not None
        and news.landed_icao
        and news.landed_icao != planned
        and can_move(event.state, State.LANDED)
    ):
        event = replace(
            event,
            state=State.LANDED,
            landed_icao=news.landed_icao,
            landed_at=news.landed_at or now,
            confirmed_at=event.confirmed_at or now,
        ).with_evidence(
            Evidence(
                "provider_landed",
                news.landed_at or now,
                f"Landed at {_name(news.landed_icao, airports)}",
                news.landed_icao,
            )  # fmt: skip
        )
        reasons.append(f"landed at {_name(news.landed_icao, airports)}")

    if event is not None and last is not None and last.emergency_squawk:
        before = event
        event = event.with_evidence(
            Evidence(
                "emergency_squawk", last.observed_at, f"Squawk {last.squawk}", None, last.source
            )  # fmt: skip
        )
        if event is not before:
            event = replace(event, confidence=min(1.0, event.confidence + cfg.emergency_bonus))
            reasons.append(f"emergency squawk {last.squawk}")

    if (
        event is not None
        and event.state == State.LANDED
        and event.landed_at is not None
        and now >= event.landed_at + timedelta(minutes=cfg.post_landing_window_minutes)
    ):
        event = replace(
            event,
            state=State.CLOSED,
            closed_at=event.landed_at + timedelta(minutes=cfg.post_landing_window_minutes),
            closure=Closure.POST_LANDING,
        )
        reasons.append("post-landing window elapsed")

    ask = bool(last and last.emergency_squawk) or (
        event is not None and event.state in (State.POSSIBLE, State.CONFIRMED)
    )
    return Decision(event, event != current, tuple(reasons), ask)


def expire(event: Event, now: datetime, cfg: DetectionConfig = DEFAULT) -> Event:
    """Close an event whose flight has had no data for ``stale_after_minutes``."""
    if event.state == State.CLOSED:
        return event
    if now - event.last_data_at < timedelta(minutes=cfg.stale_after_minutes):
        return event
    return replace(event, state=State.CLOSED, closed_at=now, closure=Closure.STALE)
