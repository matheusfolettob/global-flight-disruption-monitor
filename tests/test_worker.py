"""The worker runs the active method at that method's own interval."""

from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.ingestion.worker import Worker

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def test_fr24_keeps_its_own_interval_even_with_a_one_minute_demo_setting():
    worker = Worker(Settings(_env_file=None, polling_interval_minutes=1, fr24_interval_minutes=15))
    assert worker.due("fr24", NOW, 15)
    worker.last_method, worker.last_cycle_at = "fr24", NOW
    assert not worker.due("fr24", NOW + timedelta(minutes=1), 15)
    assert not worker.due("fr24", NOW + timedelta(minutes=14), 15)
    assert worker.due("fr24", NOW + timedelta(minutes=15), 15)


def test_simulator_uses_polling_interval_and_a_switch_runs_at_once():
    worker = Worker(Settings(_env_file=None, polling_interval_minutes=1, fr24_interval_minutes=15))
    worker.last_method, worker.last_cycle_at = "simulator", NOW
    assert worker.due("simulator", NOW + timedelta(minutes=1), 1)
    # Switching method in the dashboard runs the new method on the next tick.
    assert worker.due("fr24", NOW + timedelta(seconds=30), 15)
