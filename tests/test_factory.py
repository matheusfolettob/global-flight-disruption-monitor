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
