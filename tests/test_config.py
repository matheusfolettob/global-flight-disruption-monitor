from app.core.config import Settings


def test_defaults_follow_spec():
    settings = Settings(_env_file=None)
    assert settings.polling_interval_minutes == 15
    assert settings.post_landing_window_minutes == 30
    assert settings.provider == "simulator"


def test_empty_values_in_env_file_count_as_unset(tmp_path):
    """Bug no Mac: SIMULATOR_ANCHOR= vazio, como no .env.example, derrubava o migrate."""
    env = tmp_path / ".env"
    env.write_text("SIMULATOR_ANCHOR=\nFR24_API_TOKEN=\nPROVIDER=simulator\n")
    settings = Settings(_env_file=env)
    assert settings.simulator_anchor is None
    assert settings.fr24_api_token is None
