from app.config import Settings
from app.sources.factory import build_sources


def test_only_sources_with_keys_are_built():
    s = build_sources(Settings(_env_file=None, wingbits_api_key="k", fr24_api_token="t"))
    assert s.configured() == ["wingbits", "adsblol", "fr24"]  # adsb.lol needs no key
    assert s.budget.buckets["fr24"].limit == 1500
    assert s.budget.buckets["opensky"].reserve == 200


def test_bbox_settings():
    st = Settings(_env_file=None, opensky_bbox="", wingbits_bbox="40,0,42,4")
    assert st.opensky_area is None and st.wingbits_area == (40, 0, 42, 4)
    assert Settings(_env_file=None, monitored_airlines="vlg, azu").airlines == ["VLG", "AZU"]


def test_fr24_cap_override_only_on_its_day():
    from datetime import UTC, datetime

    from app.sources.budget import Budget

    st = Settings(_env_file=None, fr24_cap_overrides="2026-11-29:7300")
    assert st.fr24_overrides == {"2026-11-29": 7300}
    now = [datetime(2026, 11, 29, 20, tzinfo=UTC)]
    b = Budget(clock=lambda: now[0])
    b.add("fr24", "credits", st.fr24_daily_credit_cap, "day", overrides=st.fr24_overrides)
    assert b.snapshot()["fr24"]["limit"] == 7300
    now[0] = datetime(2026, 11, 30, 0, 5, tzinfo=UTC)
    assert b.snapshot()["fr24"]["limit"] == 1500
