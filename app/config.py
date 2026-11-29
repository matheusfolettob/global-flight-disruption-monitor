"""Settings, read only from environment variables (or a local .env file).

Nothing else is read from disk, so the same image runs locally and in the cloud: in the cloud
the variables come from the platform's secret store instead of a .env file.
"""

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

    # adsb.lol
    adsblol_api_key: SecretStr | None = None
    adsblol_daily_requests: int = 500

    # Flightradar24
    fr24_api_token: SecretStr | None = None
    fr24_daily_credit_cap: int = 1500

    # AeroAPI
    aeroapi_key: SecretStr | None = None
    aeroapi_monthly_cap_usd: float = 4.50

    @property
    def airlines(self) -> list[str]:
        return [a.strip().upper() for a in self.monitored_airlines.split(",") if a.strip()]

    @property
    def opensky_area(self) -> tuple[float, float, float, float] | None:
        return _bbox(self.opensky_bbox)

    @property
    def wingbits_area(self) -> tuple[float, float, float, float] | None:
        return _bbox(self.wingbits_bbox)


@lru_cache
def get_settings() -> Settings:
    return Settings()
