"""Settings, read only from environment variables (or a local .env file).

Nothing else is read from disk, so the same image runs locally and in the cloud: in the cloud
the variables come from the platform's secret store instead of a .env file.
"""

from datetime import date
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _bbox(value: str) -> tuple[float, float, float, float] | None:
    """'lamin,lomin,lamax,lomax' -> tuple; empty -> None (whole world)."""
    if not value.strip():
        return None
    parts = [float(x) for x in value.split(",")]
    if len(parts) != 4:
        raise ValueError("a bounding box needs 4 numbers: lamin,lomin,lamax,lomax")
    return parts[0], parts[1], parts[2], parts[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # General
    app_env: str = "local"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://gfdm:gfdm@db:5432/gfdm"
    monitored_airlines: str = "VLG"
    run_mode: Literal["simulator", "live"] = "simulator"

    # OpenSky
    opensky_client_id: str | None = None
    opensky_client_secret: SecretStr | None = None
    opensky_interval_seconds: int = 120
    opensky_daily_credits: int = 4000
    opensky_credit_reserve: int = 200
    # Empty = whole world (same 4 credits as any area larger than 400 square degrees).
    opensky_bbox: str = ""

    # Wingbits
    wingbits_api_key: SecretStr | None = None
    wingbits_monthly_requests: int = 30000
    # Area searched for positions; split into boxes no larger than the plan allows.
    wingbits_bbox: str = "27,-19,62,33"

    # Coverage scope (B13)
    scope_min_routes: int = 10
    """A cell is in scope with at least this many routes of the airlines crossing it..."""
    scope_min_flights_per_day: float = 3
    """...or with at least this many different monitored flights seen there per day."""

    # Routes file (Virtual Radar Server standing data), downloaded once a day
    routes_url: str = "https://vrs-standing-data.adsb.lol/routes.csv.gz"

    # Flightradar24
    fr24_api_token: SecretStr | None = None
    fr24_daily_credit_cap: int = 1900  # the Explorer plan gives 60,000 a month
    # One-off caps for given UTC days, "YYYY-MM-DD:credits[,YYYY-MM-DD:credits]".
    # Only that day uses it; every other day goes back to FR24_DAILY_CREDIT_CAP.
    fr24_cap_overrides: str = ""

    # Daily crosscheck against FR24 (B15)
    crosscheck_hour_utc: int = 3
    """The previous UTC day is checked once a day after this hour (its flights have landed)."""
    crosscheck_max_credits: int = 1500
    """FR24 credits one crosscheck run may spend; it stops and reports when it reaches it."""
    crosscheck_first_day: date | None = None
    """Days before this one (YYYY-MM-DD) are never checked automatically: a machine that started
    mid-day would spend FR24 credits on a day it only partly watched (B18)."""

    # AeroAPI
    aeroapi_key: SecretStr | None = None
    aeroapi_monthly_cap_usd: float = 4.50

    @property
    def airlines(self) -> list[str]:
        return [a.strip().upper() for a in self.monitored_airlines.split(",") if a.strip()]

    @property
    def fr24_overrides(self) -> dict[str, float]:
        out = {}
        for item in self.fr24_cap_overrides.split(","):
            if item.strip():
                day, credits = item.strip().rsplit(":", 1)
                out[day.strip()] = float(credits)
        return out

    @property
    def opensky_area(self) -> tuple[float, float, float, float] | None:
        return _bbox(self.opensky_bbox)

    @property
    def wingbits_area(self) -> tuple[float, float, float, float] | None:
        return _bbox(self.wingbits_bbox)


@lru_cache
def get_settings() -> Settings:
    return Settings()
