from app.core.config import Settings


def test_defaults_follow_spec():
    settings = Settings(_env_file=None)
    assert settings.polling_interval_minutes == 15
    assert settings.post_landing_window_minutes == 30
    assert settings.provider == "simulator"
