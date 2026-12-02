"""Event model: one occurrence per flight, moving only forward through its states."""

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum


class State(StrEnum):
    POSSIBLE = "possible"
    CONFIRMED = "confirmed"
    LANDED = "landed"
    CLOSED = "closed"


ORDER = [State.POSSIBLE, State.CONFIRMED, State.LANDED, State.CLOSED]


class Kind(StrEnum):
    DIVERSION = "diversion"
    RETURN_TO_ORIGIN = "return_to_origin"
    HOLDING = "holding"
    """Circling or a go-around near the planned destination: no other airport yet."""


class Basis(StrEnum):
    """Where the airport came from: always shown, so an estimate is never shown as fact."""

    INFERRED = "inferred"  # trajectory
    OBSERVED = "observed"  # aircraft seen on the ground there
    PROVIDER = "provider"  # FR24 said so


class Closure(StrEnum):
    POST_LANDING = "post_landing_window_elapsed"
    STALE = "no_landing_reported"
    DISMISSED = "dismissed"


@dataclass(frozen=True)
class Evidence:
    kind: str  # receding, ground_contact, provider_diverted, provider_landed, emergency_squawk
    at: datetime
    description: str
    airport_icao: str | None = None
    source: str | None = None

    @property
    def key(self) -> tuple:
        """The same finding from the same source counts once (a Wingbits snapshot and a
        Wingbits watch position are the same source)."""
        return self.kind, self.airport_icao, (self.source or "").split("-")[0]


@dataclass(frozen=True)
class Event:
    callsign: str
    origin_icao: str | None
    planned_destination_icao: str | None
    state: State
    kind: Kind
    opened_at: datetime
    last_data_at: datetime
    airport_icao: str | None = None
    basis: Basis | None = None
    confidence: float = 0.0
    flight_number: str | None = None
    icao24: str | None = None
    confirmed_at: datetime | None = None
    landed_at: datetime | None = None
    landed_icao: str | None = None
    closed_at: datetime | None = None
    closure: Closure | None = None
    evidence: tuple[Evidence, ...] = field(default_factory=tuple)

    @property
    def band(self) -> str:
        """Confidence shown as low / medium / high."""
        if self.confidence >= 0.8:
            return "high"
        if self.confidence >= 0.6:
            return "medium"
        return "low"

    @property
    def provider_confirmed(self) -> bool:
        return self.basis == Basis.PROVIDER

    def with_evidence(self, *items: Evidence) -> "Event":
        known = {e.key for e in self.evidence}
        new = [e for e in items if e.key not in known]
        return replace(self, evidence=(*self.evidence, *new)) if new else self


def can_move(current: State, new: State) -> bool:
    return ORDER.index(new) > ORDER.index(current)
