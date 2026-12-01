"""Builds the budget and every client that has a key in the settings."""

from dataclasses import dataclass

from app.config import Settings
from app.sources import fr24 as fr24_api
from app.sources import wingbits as wingbits_api
from app.sources.budget import Budget


@dataclass
class Sources:
    budget: Budget
    fr24: fr24_api.FR24Client | None = None
    wingbits: wingbits_api.WingbitsClient | None = None

    def configured(self) -> list[str]:
        return [n for n in ("fr24", "wingbits") if getattr(self, n) is not None]


def _secret(value) -> str | None:
    return value.get_secret_value() if value is not None else None


def build_sources(settings: Settings, transport=None) -> Sources:
    budget = Budget()
    budget.add(fr24_api.SOURCE, "credits", settings.fr24_daily_credit_cap, "day",
               overrides=settings.fr24_overrides)  # fmt: skip
    budget.add(wingbits_api.SOURCE, "requests", settings.wingbits_monthly_requests, "month")
    s = Sources(budget=budget)
    if token := _secret(settings.fr24_api_token):
        s.fr24 = fr24_api.FR24Client(token, budget, transport=transport)
    if key := _secret(settings.wingbits_api_key):
        s.wingbits = wingbits_api.WingbitsClient(key, budget, transport=transport)
    return s
