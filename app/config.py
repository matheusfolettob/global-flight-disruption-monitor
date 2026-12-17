"""Settings, read only from environment variables (or a local .env file).

Nothing else is read from disk, so the same image runs locally and in the cloud: in the cloud
the variables come from the platform's secret store instead of a .env file.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # General
    app_env: str = "local"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://gfdm:gfdm@db:5432/gfdm"
    monitored_airlines: str = "VLG"
    run_mode: str = "off"
    """'live' lets the worker call the paid sources; anything else keeps it from starting."""

    # Flightradar24: the list of flights (B19)
    fr24_api_token: SecretStr | None = None
    fr24_daily_credit_cap: int = 1900  # the Explorer plan gives 60,000 a month
    fr24_cap_overrides: str = ""
    """One-off caps for given UTC days, "YYYY-MM-DD:credits[,...]"; other days use the cap."""
    listing_every_minutes: int = 30
    listing_lag_minutes: int = 10
    """A flight first seen in the last minutes may not be searchable yet: the window ends here."""
    listing_backfill_hours: float = 3
    """After a stop, the list never goes further back than this (older flights have landed)."""
    fr24_landing_check: str = "all"
    """How a flight Wingbits did not see arriving ended (B26): 'all' asks FR24 for every one
    (calibration), 'unclear' only when the free guess cannot tell, 'off' never."""

    # Wingbits: positions (B20)
    wingbits_api_key: SecretStr | None = None
    wingbits_monthly_requests: int = 30000
    snapshot_every_minutes: int = 15
    watch_every_minutes: int = 2
    watch_clear_minutes: int = 45
    """A watched flight with no clue and no alert for this long leaves the watch list."""

    # Daily closure by chaining each aircraft's flights (B21)
    closure_hour_utc: int = 10
    """The previous UTC day is closed after this hour, when each aircraft has flown again."""
    closure_max_credits: int = 400
    """FR24 credits one closure may spend on the flights the chain cannot settle."""

    # Alert e-mails through Amazon SES (B29); off unless both addresses are set
    alert_email_to: str = ""
    """Recipients, comma separated (in the SES sandbox each one must be verified)."""
    alert_email_from: str = ""
    """Sender: an address or domain verified in SES."""
    aws_region: str = "us-east-2"
    dashboard_url: str = ""
    """Public address of the dashboard, for the e-mail's link (cloud-start.sh sets it)."""

    @property
    def alert_recipients(self) -> list[str]:
        return [a.strip() for a in self.alert_email_to.split(",") if a.strip()]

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
