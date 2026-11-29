"""Adapter de simulação: implementa ``FlightDataProvider`` a partir de cenários.

Totalmente determinístico. Todos os cenários são posicionados em relação a uma
âncora (``anchor``), que é a decolagem de um cenário com ``departure_offset_min = 0``.
"""

from datetime import datetime, timedelta

from app.domain.models import (
    Airport,
    ExternalFlightRef,
    FlightKey,
    FlightPlan,
    FlightPosition,
    FlightSnapshot,
)
from app.providers.base import FlightDataProvider
from app.providers.simulator.airports import AIRPORTS
from app.providers.simulator.scenario import Scenario, Waypoint, bearing_deg
from app.providers.simulator.scenarios import DEFAULT_SCENARIOS


class SimulatorProvider(FlightDataProvider):
    code = "simulator"

    def __init__(self, anchor: datetime, scenarios: tuple[Scenario, ...] = DEFAULT_SCENARIOS):
        if anchor.tzinfo is None:
            raise ValueError("anchor precisa ter fuso horário")
        self.anchor = anchor
        self.scenarios = scenarios
        self._by_external_id = {s.external_id: s for s in scenarios}

    # --- interface ------------------------------------------------------------

    def fetch_snapshots(self, now: datetime) -> list[FlightSnapshot]:
        snapshots = []
        for scenario in self.scenarios:
            t = self._t_min(scenario, now)
            if (
                -scenario.visible_before_min
                <= t
                <= scenario.landing_t_min + (scenario.visible_after_min)
            ):
                snapshots.append(self._snapshot(scenario, now, t))
        return snapshots

    def fetch_track(self, external_id: str, now: datetime) -> list[FlightPosition]:
        scenario = self._by_external_id[external_id]
        t_now = min(self._t_min(scenario, now), scenario.landing_t_min)
        positions = []
        minute = 0
        while minute <= t_now:
            positions.append(self._position(scenario, minute))
            minute += 1
        return positions

    def fetch_flight_plan(self, external_id: str, now: datetime) -> FlightPlan | None:
        scenario = self._by_external_id[external_id]
        if not scenario.route_fixes and not scenario.filed_alternates_icao:
            return None
        return FlightPlan(
            key=self._key(scenario),
            external_ref=self._ref(scenario),
            observed_at=self._departure(scenario) - timedelta(minutes=scenario.visible_before_min),
            received_at=now,
            route_fixes=scenario.route_fixes,
            filed_alternates_icao=scenario.filed_alternates_icao,
        )

    def airports(self) -> list[Airport]:
        return list(AIRPORTS.values())

    # --- internos --------------------------------------------------------------

    def _departure(self, scenario: Scenario) -> datetime:
        return self.anchor + timedelta(minutes=scenario.departure_offset_min)

    def _t_min(self, scenario: Scenario, now: datetime) -> float:
        return (now - self._departure(scenario)).total_seconds() / 60

    def _at(self, scenario: Scenario, t_min: float) -> datetime:
        return self._departure(scenario) + timedelta(minutes=t_min)

    def _key(self, scenario: Scenario) -> FlightKey:
        return FlightKey(
            airline_code=scenario.airline_code,
            flight_number=scenario.flight_number,
            operational_date=self._departure(scenario).date(),
            origin_icao=scenario.origin_icao,
        )

    def _ref(self, scenario: Scenario) -> ExternalFlightRef:
        return ExternalFlightRef(provider=self.code, external_id=scenario.external_id)

    def _provider_view(self, scenario: Scenario, t_min: float) -> dict:
        """Aplica, em ordem, as atualizações do provedor até ``t_min``."""
        view: dict = {}
        for update in sorted(scenario.provider_updates, key=lambda u: u.t_min):
            if update.t_min > t_min:
                break
            for name in (
                "status",
                "diverted",
                "reported_destination_icao",
                "actual_arrival_icao",
                "actual_arrival_t_min",
            ):
                value = getattr(update, name)
                if value is not None:
                    view[name] = value
        return view

    def _position(self, scenario: Scenario, t_min: float) -> FlightPosition:
        wps = scenario.waypoints
        if t_min <= wps[0].t_min:
            prev, nxt, frac = wps[0], wps[1], 0.0
        elif t_min >= wps[-1].t_min:
            prev, nxt, frac = wps[-2], wps[-1], 1.0
        else:
            i = next(i for i, w in enumerate(wps) if w.t_min > t_min)
            prev, nxt = wps[i - 1], wps[i]
            frac = (t_min - prev.t_min) / (nxt.t_min - prev.t_min)
        lat = prev.latitude + (nxt.latitude - prev.latitude) * frac
        lon = prev.longitude + (nxt.longitude - prev.longitude) * frac
        on_ground = (
            t_min <= wps[0].t_min
            or t_min >= wps[-1].t_min
            # Parada no meio do voo: dois waypoints seguidos no solo.
            or (prev.altitude_ft == 0 and (nxt.altitude_ft == 0 or frac == 0))
        )
        return FlightPosition(
            observed_at=self._at(scenario, t_min),
            latitude=lat,
            longitude=lon,
            altitude_ft=0 if on_ground else _lerp_int(prev, nxt, frac, "altitude_ft"),
            ground_speed_kt=0 if on_ground else _lerp_int(prev, nxt, frac, "ground_speed_kt"),
            heading_deg=bearing_deg(prev.latitude, prev.longitude, nxt.latitude, nxt.longitude),
            on_ground=on_ground,
        )

    def _snapshot(self, scenario: Scenario, now: datetime, t_min: float) -> FlightSnapshot:
        view = self._provider_view(scenario, t_min)
        arrival_t = view.get("actual_arrival_t_min")
        airborne_or_after = t_min >= 0
        return FlightSnapshot(
            key=self._key(scenario),
            external_ref=self._ref(scenario),
            observed_at=now,
            received_at=now,
            planned_destination_icao=scenario.planned_destination_icao,
            reported_destination_icao=view.get("reported_destination_icao"),
            provider_status_raw=view.get("status"),
            provider_reports_diversion=view.get("diverted"),
            scheduled_departure_at=self._departure(scenario),
            actual_departure_at=self._departure(scenario) if airborne_or_after else None,
            actual_arrival_at=self._at(scenario, arrival_t) if arrival_t is not None else None,
            actual_arrival_icao=view.get("actual_arrival_icao"),
            position=self._position(scenario, t_min) if airborne_or_after else None,
            callsign=f"{scenario.airline_code}{scenario.flight_number}",
            aircraft_type="A320",
        )


def _lerp_int(a: Waypoint, b: Waypoint, frac: float, attr: str) -> int:
    return int(round(getattr(a, attr) + (getattr(b, attr) - getattr(a, attr)) * frac))
