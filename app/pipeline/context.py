"""What the jobs share between runs. Everything here can be rebuilt after a restart."""

from dataclasses import dataclass, field
from datetime import datetime

from app.config import Settings
from app.notify import Mailer
from app.sources.factory import Sources
from app.sources.models import Airport


@dataclass
class Context:
    settings: Settings
    sources: Sources
    airports: dict[str, Airport] = field(default_factory=dict)
    last_confirm: dict[int, datetime] = field(default_factory=dict)
    """Flight id -> last confirmation call, so a flight is asked at most every 10 minutes."""
    with_path: set[tuple[int, str]] = field(default_factory=set)
    """(flight id, "open" or "end"): Wingbits paths already fetched for an alert."""
    last_watch_at: datetime | None = None
    unlisted: dict[str, datetime] = field(default_factory=dict)
    """Callsign of an airline aircraft not in the list -> when the snapshot first saw it."""
    looked_up: set[str] = field(default_factory=set)
    """Unlisted callsigns already asked to FR24 (once each)."""
    landing_asked: dict[int, tuple[int, datetime]] = field(default_factory=dict)
    """Flight id -> (times asked, last time) by the landing check."""
    route_cells: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)
    """Cache: grid cells crossed by an origin-destination pair."""
    mailer: Mailer | None = None
    """Sends the alert e-mails (B29); None when they are off."""
