"""Ask the providers about one flight with an open, unconfirmed alert.

Runs only for flights with an open alert not yet known to have landed, at most every
``CONFIRM_EVERY`` per flight, so the paid calls stay few. After a provider confirmed the
airport only FR24 is asked, for the landing. Each provider is optional: a missing
key, a failure or an exhausted budget is recorded and the other still runs.

1. Flightradar24 flight summary, by ``fr24_id`` (1 credit while live): actual destination
   (``dest_icao_actual``) and landing.
2. Wingbits ``/flights/{hex}`` (1 request): the autopilot's selected heading and altitude
   and the emergency status.

The result lists every signal; deciding what to do with them is the engine's job
(``ProviderNews.from_confirmation``). AeroAPI comes back in a later stage.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.sources.http import SourceError
from app.sources.models import AutopilotState, FlightSummary

logger = logging.getLogger(__name__)

CONFIRM_EVERY = timedelta(minutes=10)


@dataclass(frozen=True)
class Suspect:
    callsign: str
    fr24_id: str
    icao24: str | None = None


@dataclass(frozen=True)
class Signal:
    source: str
    kind: str  # diverted_to, landed, emergency
    airport_icao: str | None = None
    at: datetime | None = None
    detail: str = ""


@dataclass
class ConfirmationResult:
    suspect: Suspect
    fr24: FlightSummary | None = None
    autopilot: AutopilotState | None = None
    signals: list[Signal] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def fr24_signals(summary: FlightSummary) -> list[Signal]:
    """What one FR24 flight summary says: diverted to, landed at."""
    out = []
    if summary.diverted_to:
        out.append(Signal("fr24", "diverted_to", summary.diverted_to, summary.last_seen,
                          f"planned {summary.planned_destination_icao}"))  # fmt: skip
    if summary.landed_at:
        out.append(Signal("fr24", "landed", summary.actual_destination_icao, summary.landed_at))
    return out


def _fr24_step(result: ConfirmationResult, fr24) -> None:
    rows = fr24.summaries_by_ids([result.suspect.fr24_id])
    summary = rows[0] if rows else None
    result.fr24 = summary
    if summary is not None:
        result.signals += fr24_signals(summary)


def _wingbits_step(result: ConfirmationResult, wingbits) -> None:
    if not result.suspect.icao24:
        return
    _, autopilot = wingbits.flight(result.suspect.icao24)
    result.autopilot = autopilot
    if autopilot and autopilot.emergency:
        result.signals.append(
            Signal("wingbits", "emergency", None, autopilot.observed_at, autopilot.emergency)
        )


def confirm(suspect: Suspect, fr24=None, wingbits=None) -> ConfirmationResult:
    result = ConfirmationResult(suspect=suspect)
    for name, client, step in (("fr24", fr24, _fr24_step), ("wingbits", wingbits, _wingbits_step)):
        if client is None:
            continue
        try:
            step(result, client)
        except SourceError as exc:
            logger.warning("confirmation via %s failed for %s: %s", name, suspect.callsign, exc)
            result.errors[name] = str(exc)
    return result
