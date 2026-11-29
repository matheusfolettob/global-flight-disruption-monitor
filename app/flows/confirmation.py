"""Flow 3 — ask the providers about one suspected flight.

Only runs for flights the detection already marked as a possible diversion, so the paid
calls stay few. Each provider is optional: a missing key, a failure or an exhausted budget is
recorded and the others still run.

1. Flightradar24 flight summary: actual destination (``dest_icao_actual``) and landing.
2. AeroAPI: the ``diverted`` flag and the destination FlightAware shows now. A different
   destination without the flag counts only on a checked route with the same origin.
3. Wingbits: the autopilot's selected heading and altitude, emergency status, and the track.

The result lists every signal; deciding what to do with them is the detection's job.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime

from app.sources.http import SourceError
from app.sources.models import (
    AeroFlight,
    AutopilotState,
    FlightSummary,
    TrackPoint,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Suspect:
    callsign: str
    planned_destination_icao: str | None
    icao24: str | None = None
    origin_icao: str | None = None
    route_verified: bool = False
    flight_number: str | None = None  # VY1234 or VLG1234, for AeroAPI
    fr24_id: str | None = None


@dataclass(frozen=True)
class Signal:
    source: str
    kind: str  # diverted_to, diverted_flag, landed, emergency, destination_changed,
    #            route_mismatch (another flight or a wrong route: never counts as a diversion)
    airport_icao: str | None = None
    at: datetime | None = None
    detail: str = ""


@dataclass
class ConfirmationResult:
    suspect: Suspect
    fr24: FlightSummary | None = None
    aeroapi: AeroFlight | None = None
    autopilot: AutopilotState | None = None
    track: list[TrackPoint] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def provider_confirms(self) -> bool:
        """A provider itself said the flight went somewhere else."""
        return any(s.kind in {"diverted_to", "diverted_flag"} for s in self.signals)

    @property
    def confirmed_airport(self) -> str | None:
        for s in self.signals:
            if s.kind in {"diverted_to", "diverted_flag"} and s.airport_icao:
                return s.airport_icao
        return None


def _fr24_step(result: ConfirmationResult, fr24) -> None:
    s = result.suspect
    if s.fr24_id:
        rows = fr24.summaries_by_ids([s.fr24_id])
        summary = rows[0] if rows else None
    else:
        summary = fr24.latest_by_callsign(s.callsign)
    result.fr24 = summary
    if summary is None:
        return
    if summary.diverted_to:
        result.signals.append(
            Signal(
                "fr24",
                "diverted_to",
                summary.diverted_to,
                summary.last_seen,
                f"planned {summary.planned_destination_icao}",
            )  # fmt: skip
        )
    if summary.landed_at:
        result.signals.append(
            Signal("fr24", "landed", summary.actual_destination_icao, summary.landed_at)
        )


def _aeroapi_step(result: ConfirmationResult, aeroapi) -> None:
    s = result.suspect
    ident = s.flight_number or (result.fr24.flight if result.fr24 else None) or s.callsign
    flight = aeroapi.current_flight(ident)
    result.aeroapi = flight
    if flight is None:
        return
    if flight.diverted:
        result.signals.append(
            Signal(
                "aeroapi",
                "diverted_flag",
                flight.destination_icao,
                flight.actual_on,
                flight.status or "",
            )  # fmt: skip
        )
    elif (
        flight.destination_icao
        and s.planned_destination_icao
        and flight.destination_icao != s.planned_destination_icao
    ):
        # A different destination without the diverted flag counts only when it is the same
        # flight on a checked route: same origin, route verified. Otherwise our route (or
        # the flight AeroAPI matched) is wrong, not the aircraft (2026-11-29: FLR, BIO).
        same_flight = bool(flight.origin_icao) and flight.origin_icao == s.origin_icao
        kind = "destination_changed" if same_flight and s.route_verified else "route_mismatch"
        result.signals.append(
            Signal(
                "aeroapi",
                kind,
                flight.destination_icao,
                None,
                f"planned {s.planned_destination_icao}; AeroAPI {flight.origin_icao}"
                f"-{flight.destination_icao}",
            )  # fmt: skip
        )


def _wingbits_step(result: ConfirmationResult, wingbits, with_track: bool) -> None:
    s = result.suspect
    icao24 = s.icao24 or (result.fr24.icao24 if result.fr24 else None)
    if not icao24:
        return
    _, autopilot = wingbits.flight(icao24)
    result.autopilot = autopilot
    if autopilot and autopilot.emergency:
        result.signals.append(
            Signal("wingbits", "emergency", None, autopilot.observed_at, autopilot.emergency)
        )
    if with_track:
        result.track = wingbits.path(icao24)


def confirm(
    suspect: Suspect, fr24=None, aeroapi=None, wingbits=None, with_track: bool = True
) -> ConfirmationResult:
    result = ConfirmationResult(suspect=suspect)
    steps = [
        ("fr24", fr24, lambda c: _fr24_step(result, c)),
        ("aeroapi", aeroapi, lambda c: _aeroapi_step(result, c)),
        ("wingbits", wingbits, lambda c: _wingbits_step(result, c, with_track)),
    ]
    for name, client, step in steps:
        if client is None:
            continue
        try:
            step(client)
        except SourceError as exc:
            logger.warning("confirmation via %s failed for %s: %s", name, suspect.callsign, exc)
            result.errors[name] = str(exc)
    return result
