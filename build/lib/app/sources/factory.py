"""Builds the budget and every client that has a key in the settings."""

from dataclasses import dataclass

from app.config import Settings
from app.sources import adsblol as adsblol_api
from app.sources import aeroapi as aeroapi_api
from app.sources import fr24 as fr24_api
from app.sources import opensky as opensky_api
from app.sources import wingbits as wingbits_api
from app.sources.budget import Budget


@dataclass
class Sources:
    budget: Budget
    opensky: opensky_api.OpenSkyClient | None = None
    wingbits: wingbits_api.WingbitsClient | None = None
    adsblol: adsblol_api.AdsbLolClient | None = None
    fr24: fr24_api.FR24Client | None = None
    aeroapi: aeroapi_api.AeroApiClient | None = None

    def configured(self) -> list[str]:
        names = ("opensky", "wingbits", "adsblol", "fr24", "aeroapi")
        return [n for n in names if getattr(self, n) is not None]


def _secret(value) -> str | None:
    return value.get_secret_value() if value is not None else None


def build_sources(settings: Settings, transport=None) -> Sources:
    budget = Budget()
    budget.add(
        opensky_api.SOURCE,
        "credits",
        settings.opensky_daily_credits,
        "day",
        reserve=settings.opensky_credit_reserve,
    )
    budget.add(wingbits_api.SOURCE, "requests", settings.wingbits_monthly_requests, "month")
    budget.add(adsblol_api.SOURCE, "requests", settings.adsblol_daily_requests, "day")
    budget.add(
        fr24_api.SOURCE,
        "credits",
        settings.fr24_daily_credit_cap,
        "day",
        overrides=settings.fr24_overrides,
    )
    budget.add(aeroapi_api.SOURCE, "usd", settings.aeroapi_monthly_cap_usd, "month")

    s = Sources(budget=budget)
    os_secret = _secret(settings.opensky_client_secret)
    if settings.opensky_client_id and os_secret:
        s.opensky = opensky_api.OpenSkyClient(
            settings.opensky_client_id, os_secret, budget, transport=transport
        )
    if key := _secret(settings.wingbits_api_key):
        s.wingbits = wingbits_api.WingbitsClient(key, budget, transport=transport)
    s.adsblol = adsblol_api.AdsbLolClient(
        budget, api_key=_secret(settings.adsblol_api_key), transport=transport
    )
    if token := _secret(settings.fr24_api_token):
        s.fr24 = fr24_api.FR24Client(token, budget, transport=transport)
    if key := _secret(settings.aeroapi_key):
        s.aeroapi = aeroapi_api.AeroApiClient(key, budget, transport=transport)
    return s
