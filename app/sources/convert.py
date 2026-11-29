"""Small conversions shared by the clients."""

from datetime import UTC, datetime

M_TO_FT = 3.28084
MS_TO_KT = 1.94384
MS_TO_FPM = 196.850


def parse_time(value) -> datetime | None:
    """ISO 8601 string (with or without zone; no zone = UTC) or Unix seconds -> aware UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        # Unix milliseconds are larger than any plausible Unix seconds value.
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, UTC)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def as_int(value) -> int | None:
    """Round numbers; anything non-numeric (e.g. 'ground' in ADS-B altitude) -> None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return round(value)
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def clean(value, size: int | None = None) -> str | None:
    """Stripped, upper-cased text; None when empty (or longer than ``size``)."""
    text = str(value or "").strip().upper()
    if not text or (size and len(text) > size):
        return None
    return text


def callsign_matches(callsign: str | None, airlines: list[str]) -> bool:
    """True when the callsign starts with one of the airline ICAO codes (VLG24CL -> VLG),
    or is one of them exactly (a single watched flight, e.g. RYR4AB)."""
    if not callsign:
        return False
    return any(
        callsign == a or (callsign.startswith(a) and callsign[len(a) : len(a) + 1].isdigit())
        for a in airlines
    )
