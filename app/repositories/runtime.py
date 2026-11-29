"""Settings changed from the dashboard while the monitor runs, kept in ``runtime_settings``.

The API writes them; the worker reads them at the start of every cycle, so a change takes
effect on the next cycle without editing .env or restarting.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.repositories import models as m

COLLECTION_METHOD = "collection_method"
OPENSKY_REMAINING = "opensky_remaining"
OPENSKY_REMAINING_AT = "opensky_remaining_at"

INTERVAL_PREFIX = "interval_minutes:"
MIN_INTERVAL = 1
MAX_INTERVAL = 120
# Rough number of Vueling flights in the air at once, for the credit estimate.
TYPICAL_FLIGHTS_IN_AIR = 100

FR24 = "fr24"
HYBRID = "hybrid"
SIMULATOR = "simulator"


def get_value(session: Session, key: str) -> str | None:
    return session.scalar(select(m.RuntimeSetting.value).where(m.RuntimeSetting.key == key))


def set_value(session: Session, key: str, value: str) -> None:
    now = datetime.now(UTC)
    session.execute(
        insert(m.RuntimeSetting)
        .values(key=key, value=value, updated_at=now)
        .on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_at": now})
    )


def opensky_configured(settings: Settings) -> bool:
    return bool(settings.opensky_client_id and settings.opensky_client_secret)


def fr24_configured(settings: Settings) -> bool:
    return bool(settings.fr24_api_token and settings.fr24_api_token.get_secret_value())


def unavailable_reason(settings: Settings, method: str) -> str | None:
    """Why ``method`` can't be used with the keys in .env, or None when it can."""
    if method == SIMULATOR:
        return None
    if not fr24_configured(settings):
        return "Add FR24_API_TOKEN to .env and restart."
    if method == HYBRID and not opensky_configured(settings):
        return "Add OPENSKY_CLIENT_ID and OPENSKY_CLIENT_SECRET to .env and restart."
    return None


def default_method(settings: Settings) -> str:
    """Method used until one is picked in the dashboard: PROVIDER and COLLECTION_METHOD."""
    if settings.provider == "simulator":
        return SIMULATOR
    return settings.collection_method


def active_method(session: Session, settings: Settings) -> str:
    """The method the next cycle uses: the one picked in the dashboard, if its keys exist.

    PROVIDER in .env is only the starting point; the dashboard choice wins.
    """
    for method in (get_value(session, COLLECTION_METHOD), default_method(settings), FR24):
        if method in (SIMULATOR, FR24, HYBRID) and not unavailable_reason(settings, method):
            return method
    return SIMULATOR


def opensky_remaining(session: Session) -> tuple[int | None, datetime | None]:
    value = get_value(session, OPENSKY_REMAINING)
    at = get_value(session, OPENSKY_REMAINING_AT)
    return (
        int(value) if value is not None else None,
        datetime.fromisoformat(at) if at else None,
    )


def interval_group(method: str) -> str:
    """Both Flightradar24 methods share one interval; the simulator has its own."""
    return SIMULATOR if method == SIMULATOR else FR24


def default_interval(settings: Settings, method: str) -> int:
    if interval_group(method) == SIMULATOR:
        return settings.polling_interval_minutes
    return settings.fr24_interval_minutes


def interval_minutes(session: Session, settings: Settings, method: str) -> int:
    """Cycle interval of ``method``: set in the dashboard, else from .env."""
    value = get_value(session, INTERVAL_PREFIX + interval_group(method))
    if value and value.isdigit() and MIN_INTERVAL <= int(value) <= MAX_INTERVAL:
        return int(value)
    return default_interval(settings, method)


def set_interval(session: Session, method: str, minutes: int) -> None:
    set_value(session, INTERVAL_PREFIX + interval_group(method), str(minutes))


# "Flightradar24 only" (full search): live positions full, 8 credits per flight per cycle,
# plus about 1 credit per new or landing flight for its summary.
FR24_FULL_CREDITS_PER_FLIGHT = 8
# 1-minute follow-up of a flight with an open event: positions light 6 + summary light 1.
FR24_FOLLOW_UP_CREDITS = 7


def fr24_credits_per_day(interval: int) -> int:
    """Estimate for the fr24 method with ``TYPICAL_FLIGHTS_IN_AIR`` flights in the air."""
    return TYPICAL_FLIGHTS_IN_AIR * FR24_FULL_CREDITS_PER_FLIGHT * (24 * 60 // interval)


FR24_USAGE_PREFIX = "fr24_usage:"


def save_fr24_usage(session: Session, period: str, credits: int, at: datetime) -> None:
    """Last good reading of FR24 /api/usage, shared by the API meter and the worker's cap."""
    set_value(session, f"{FR24_USAGE_PREFIX}{period}", f"{credits}@{at.isoformat()}")


def fr24_usage(session: Session, period: str) -> tuple[int | None, datetime | None]:
    value = get_value(session, f"{FR24_USAGE_PREFIX}{period}")
    if not value or "@" not in value:
        return None, None
    credits, at = value.split("@", 1)
    return int(credits), datetime.fromisoformat(at)


def same_data_methods(method: str) -> list[str]:
    """Methods whose data the dashboard shows together: simulated or real, never mixed."""
    return [SIMULATOR] if method == SIMULATOR else [FR24, HYBRID]


def position_providers(method: str) -> list[str]:
    """Provider codes whose positions belong to ``method``'s kind of data."""
    return ["simulator"] if method == SIMULATOR else ["flightradar24", "opensky"]


FR24_WINDOW_END = "fr24_window_end"
# Search areas per airline that answered below FR24's 20-flight cap (see FR24Client.areas).
FR24_AREAS = "fr24_areas"


def fr24_flying_ids(session: Session, since: datetime) -> set[str]:
    """FR24 ids of flights seen in the air (no arrival) since ``since``: read again on resume."""
    rows = session.scalars(
        select(m.FlightExternalId.external_id)
        .join(m.Provider, m.FlightExternalId.provider_id == m.Provider.id)
        .join(m.FlightSnapshot, m.FlightSnapshot.flight_id == m.FlightExternalId.flight_id)
        .where(
            m.Provider.code == "flightradar24",
            m.FlightSnapshot.received_at >= since,
            m.FlightSnapshot.actual_arrival_at.is_(None),
        )
        .distinct()
    )
    return set(rows)


# --- Airlines monitored, chosen in the dashboard ------------------------------------------

AIRLINES = "airlines"
AIRLINE_STATUS = "airline_status"

# Known airlines, ICAO -> (IATA, name): what the dashboard suggests. Others can be added by
# ICAO code too. ICAO is what FR24 filters on (operating_as); IATA is what the screen shows.
CATALOG: dict[str, tuple[str, str]] = {
    "VLG": ("VY", "Vueling"),
    "IBE": ("IB", "Iberia"),
    "IBS": ("I2", "Iberia Express"),
    "ANE": ("YW", "Air Nostrum"),
    "AEA": ("UX", "Air Europa"),
    "VOE": ("V7", "Volotea"),
    "RYR": ("FR", "Ryanair"),
    "EZY": ("U2", "easyJet"),
    "EJU": ("EC", "easyJet Europe"),
    "WZZ": ("W6", "Wizz Air"),
    "TAP": ("TP", "TAP Air Portugal"),
    "AFR": ("AF", "Air France"),
    "TVF": ("TO", "Transavia France"),
    "TRA": ("HV", "Transavia"),
    "KLM": ("KL", "KLM"),
    "DLH": ("LH", "Lufthansa"),
    "EWG": ("EW", "Eurowings"),
    "SWR": ("LX", "Swiss"),
    "AUA": ("OS", "Austrian"),
    "BAW": ("BA", "British Airways"),
    "SHT": ("BA", "British Airways Shuttle"),
    "BEL": ("SN", "Brussels Airlines"),
    "ITY": ("AZ", "ITA Airways"),
    "NOZ": ("DY", "Norwegian"),
    "SAS": ("SK", "SAS"),
    "FIN": ("AY", "Finnair"),
    "EIN": ("EI", "Aer Lingus"),
    "AEE": ("A3", "Aegean"),
    "THY": ("TK", "Turkish Airlines"),
    "PGT": ("PC", "Pegasus"),
    "RAM": ("AT", "Royal Air Maroc"),
    "BTI": ("BT", "airBaltic"),
    "LOT": ("LO", "LOT Polish Airlines"),
    "CFG": ("DE", "Condor"),
    "EXS": ("LS", "Jet2"),
    "TOM": ("BY", "TUI Airways"),
    "BCS": ("QY", "European Air Transport"),
    "UAE": ("EK", "Emirates"),
    "QTR": ("QR", "Qatar Airways"),
}


def resolve_airline(code: str) -> str | None:
    """ICAO code for an ICAO (any 3 letters) or a catalog IATA code; None if unknown."""
    code = code.strip().upper()
    if code in CATALOG or (len(code) == 3 and code.isalpha()):
        return code
    matches = [icao for icao, (iata, _) in CATALOG.items() if iata == code]
    return matches[0] if matches else None


def get_airlines(session: Session, settings: Settings) -> list[dict]:
    """[{icao, iata, name, enabled}] in the order they were added."""
    value = get_value(session, AIRLINES)
    if value:
        items = json.loads(value)
    else:
        items = [
            {"icao": a.strip().upper(), "enabled": True}
            for a in settings.monitored_airlines.split(",")
            if a.strip()
        ]
    out = []
    for item in items:
        iata, name = CATALOG.get(item["icao"], (None, item["icao"]))
        out.append({"icao": item["icao"], "iata": iata, "name": name, "enabled": item["enabled"]})
    return out


def save_airlines(session: Session, items: list[dict]) -> None:
    set_value(
        session,
        AIRLINES,
        json.dumps([{"icao": i["icao"], "enabled": bool(i["enabled"])} for i in items]),
    )


def enabled_airlines(session: Session, settings: Settings) -> list[str]:
    return [a["icao"] for a in get_airlines(session, settings) if a["enabled"]]


def airline_status(session: Session) -> dict[str, dict]:
    """{icao: {"searched_at": iso, "flights": n}} from the last searches."""
    value = get_value(session, AIRLINE_STATUS)
    return json.loads(value) if value else {}


def save_airline_status(session: Session, searched: list[str], counts: dict[str, int],
                        at: datetime) -> None:  # fmt: skip
    status = airline_status(session)
    for icao in searched:
        status[icao] = {"searched_at": at.isoformat(), "flights": counts.get(icao, 0)}
    set_value(session, AIRLINE_STATUS, json.dumps(status))


SCHEDULE = "schedule"


def save_schedule(
    session: Session, next_cycle_at: datetime, next_follow_up_at: datetime | None
) -> None:
    """Next full cycle and next 1-minute follow-up (None: no flight to follow), from the worker."""
    value = {
        "next_cycle_at": next_cycle_at.isoformat(),
        "next_follow_up_at": next_follow_up_at.isoformat() if next_follow_up_at else None,
    }
    set_value(session, SCHEDULE, json.dumps(value))


def schedule(session: Session) -> tuple[datetime | None, datetime | None]:
    value = get_value(session, SCHEDULE)
    if not value:
        return None, None
    data = json.loads(value)
    return tuple(
        datetime.fromisoformat(data[k]) if data.get(k) else None
        for k in ("next_cycle_at", "next_follow_up_at")
    )
