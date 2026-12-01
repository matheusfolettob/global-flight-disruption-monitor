"""What the jobs share between runs. Everything here can be rebuilt after a restart."""

from dataclasses import dataclass, field
from datetime import datetime

from app.config import Settings
from app.sources.factory import Sources
from app.sources.models import Airport


@dataclass
class Context:
    settings: Settings
    sources: Sources
    airports: dict[str, Airport] = field(default_factory=dict)
    last_confirm: dict[int, datetime] = field(default_factory=dict)
    """Flight id -> last confirmation call, so a flight is asked at most every 10 minutes."""
    with_path: set[int] = field(default_factory=set)
    """Flights whose Wingbits path was already fetched (once per alert)."""
    last_watch_at: datetime | None = None
    route_cells: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)
    """Cache: grid cells crossed by an origin-destination pair."""
