from datetime import UTC, datetime

from app.config import Settings
from app.sources.budget import Budget
from app.sources.factory import build_sources


def test_only_sources_with_keys_are_built():
    s = build_sources(Settings(_env_file=None, fr24_api_token="t"))
    assert s.configured() == ["fr24"]
    assert s.budget.buckets["fr24"].limit == 1900
    assert s.budget.buckets["wingbits"].limit == 30000
    both = build_sources(Settings(_env_file=None, wingbits_api_key="k", fr24_api_token="t"))
    assert both.configured() == ["fr24", "wingbits"]


def test_airlines_setting():
    assert Settings(_env_file=None, monitored_airlines="vlg, azu").airlines == ["VLG", "AZU"]


def test_fr24_cap_override_only_on_its_day():
    st = Settings(_env_file=None, fr24_cap_overrides="2026-11-29:7300")
    assert st.fr24_overrides == {"2026-11-29": 7300}
    now = [datetime(2026, 11, 29, 20, tzinfo=UTC)]
    b = Budget(clock=lambda: now[0])
    b.add("fr24", "credits", st.fr24_daily_credit_cap, "day", overrides=st.fr24_overrides)
    assert b.snapshot()["fr24"]["limit"] == 7300
    now[0] = datetime(2026, 11, 30, 0, 5, tzinfo=UTC)
    assert b.snapshot()["fr24"]["limit"] == 1900


def test_pace_of_a_monthly_bucket():
    now = [datetime(2026, 12, 16, 12, tzinfo=UTC)]  # half of December gone
    b = Budget(clock=lambda: now[0])
    b.add("wingbits", "requests", 30000, "month")
    b.charge("wingbits", 15000)
    assert round(b.pace("wingbits"), 2) == 1.0  # on track
    b.charge("wingbits", 15000)
    assert round(b.pace("wingbits"), 1) == 2.0  # twice as fast as the month allows
    b.add("fr24", "credits", 1900, "day")
    assert b.pace("fr24") == 1.0  # daily buckets are not paced
