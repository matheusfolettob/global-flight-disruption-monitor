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


def test_follow_up_every_minute_only_for_flights_in_possible_or_confirmed(monkeypatch):
    import app.ingestion.worker as w

    worker = Worker(Settings(_env_file=None, fr24_interval_minutes=15))

    class Fake:
        code = "flightradar24"
        fast_ids: set = set()

    provider = Fake()
    worker.providers["flightradar24"] = provider
    seen = {}

    def fake_ids(session, code, states=None):
        seen["states"] = states
        return {"abc"}

    def fake_cycle(session, prov, now, settings):
        seen["ids"] = set(prov.fast_ids)
        seen["label"] = settings.run_label
        return "ran"

    monkeypatch.setattr(w, "open_event_external_ids", fake_ids)
    monkeypatch.setattr(w, "run_cycle", fake_cycle)
    assert worker.fast_tick(None, "fr24", NOW) == "ran"
    assert seen == {"states": ["possible", "confirmed"], "ids": {"abc"}, "label": "fr24-follow-up"}
    assert provider.fast_ids == set()
    assert worker.fast_tick(None, "fr24", NOW + timedelta(seconds=20)) is None  # not a minute yet
    assert worker.fast_tick(None, "hybrid", NOW + timedelta(minutes=2)) is None


def test_airline_turned_on_gets_an_extra_search_only_if_not_searched_recently(monkeypatch):
    import app.ingestion.worker as w
    from app.repositories import runtime

    worker = Worker(Settings(_env_file=None, fr24_interval_minutes=15))

    class Fake:
        code = "flightradar24"
        collection = "positions"
        extra_airlines: list = []
        airlines: list = []
        last_counts = {"IBE": 4}

    worker.providers["flightradar24"] = Fake()
    recent = {"VLG": {"searched_at": (NOW - timedelta(minutes=5)).isoformat(), "flights": 1}}
    monkeypatch.setattr(runtime, "airline_status", lambda session: recent)
    saved = {}
    monkeypatch.setattr(
        runtime, "save_airline_status", lambda s, searched, counts, at: saved.update(dict(
            searched=searched))
    )  # fmt: skip
    seen = {}

    def fake_cycle(session, prov, now, settings):
        seen["extra"] = list(prov.extra_airlines)
        seen["label"] = settings.run_label
        return "ran"

    class Session:
        def commit(self):
            pass

    monkeypatch.setattr(w, "run_cycle", fake_cycle)
    monkeypatch.setattr(w, "_save_fr24_usage", lambda *a: None)
    assert worker.extra_tick(Session(), "fr24", NOW, 15, ["VLG", "IBE"]) == "ran"
    assert seen == {"extra": ["IBE"], "label": "fr24-extra"}  # VLG was searched 5 min ago
    assert saved == {"searched": ["IBE"]}
    assert worker.extra_tick(Session(), "hybrid", NOW, 15, ["VLG", "IBE"]) is None


def test_next_cycle_and_follow_up_times_are_saved_for_the_countdown(monkeypatch):
    import app.ingestion.worker as w

    worker = Worker(Settings(_env_file=None, fr24_interval_minutes=15))
    saved = {}

    class Session:
        def commit(self):
            saved["committed"] = True

        def rollback(self):
            pass

    class Fake:
        code = "flightradar24"

    worker.providers["flightradar24"] = Fake()
    monkeypatch.setattr(
        w.runtime, "save_schedule", lambda s, c, f: saved.update(cycle=c, follow_up=f)
    )
    suspects: set = set()
    monkeypatch.setattr(w, "open_event_external_ids", lambda s, code, states=None: suspects)

    worker.last_method, worker.last_cycle_at = "fr24", NOW
    worker.save_schedule(Session(), "fr24", 15, NOW + timedelta(minutes=3))
    assert saved["cycle"] == NOW + timedelta(minutes=15)
    assert saved["follow_up"] is None  # no flight in possible/confirmed

    suspects.add("abc")
    worker.last_fast_at = NOW + timedelta(minutes=3)
    worker.save_schedule(Session(), "fr24", 15, NOW + timedelta(minutes=3))
    assert saved["follow_up"] == NOW + timedelta(minutes=4)

    # Method just switched: the next tick runs it.
    worker.save_schedule(Session(), "simulator", 1, NOW + timedelta(minutes=3))
    assert saved["cycle"] == NOW + timedelta(minutes=4)
    assert saved["follow_up"] is None


def test_restart_waits_for_the_scheduled_cycle_when_the_last_one_is_recent(monkeypatch):
    """Stop and start 2 min after a cycle: no provider call until last cycle + interval."""
    import app.ingestion.worker as w

    worker = Worker(Settings(_env_file=None, fr24_interval_minutes=15))
    last = NOW - timedelta(minutes=2)
    monkeypatch.setattr(w, "last_full_run_at", lambda s, method: last)
    status = {"VLG": {"searched_at": last.isoformat(), "flights": 1}}
    monkeypatch.setattr(w.runtime, "airline_status", lambda s: status)
    suspects: set = set()
    monkeypatch.setattr(w, "open_event_external_ids", lambda s, code, states=None: suspects)

    class Fake:
        code = "flightradar24"

    monkeypatch.setattr(worker, "provider_for", lambda method: Fake())

    worker.restore(None, "fr24", 15, ["VLG"], NOW)
    assert worker.last_cycle_at == last
    assert not worker.due("fr24", NOW, 15)
    assert worker.due("fr24", last + timedelta(minutes=15), 15)

    # An airline with no recent search, or a flight to follow every minute: run now.
    for case in ("airline", "suspect"):
        fresh = Worker(Settings(_env_file=None, fr24_interval_minutes=15))
        monkeypatch.setattr(fresh, "provider_for", lambda method: Fake())
        airlines = ["VLG", "AZU"] if case == "airline" else ["VLG"]
        if case == "suspect":
            suspects.add("abc")
        fresh.restore(None, "fr24", 15, airlines, NOW)
        assert fresh.due("fr24", NOW, 15)

    # Last cycle older than the interval: run now.
    old = Worker(Settings(_env_file=None, fr24_interval_minutes=15))
    monkeypatch.setattr(w, "last_full_run_at", lambda s, method: NOW - timedelta(minutes=20))
    old.restore(None, "fr24", 15, ["VLG"], NOW)
    assert old.due("fr24", NOW, 15)


def test_extra_search_never_repeats_every_minute_when_saving_the_status_fails(monkeypatch):
    """The status save failing (as with 6+ airlines before) once made the paid extra search
    run again every minute."""
    import app.ingestion.worker as w

    worker = Worker(Settings(_env_file=None, fr24_interval_minutes=15))
    calls = []

    class Fake:
        code = "flightradar24"
        collection = "positions"
        extra_airlines: list = []
        airlines: list = []
        last_counts: dict = {}

    worker.providers["flightradar24"] = Fake()
    monkeypatch.setattr(w.runtime, "airline_status", lambda s: {})  # never saved

    def broken_save(*a):
        raise RuntimeError("value too long")

    monkeypatch.setattr(w.runtime, "save_airline_status", broken_save)
    monkeypatch.setattr(w, "_save_fr24_usage", lambda *a: None)
    monkeypatch.setattr(w, "run_cycle", lambda *a: calls.append(1) or "ran")

    class Session:
        def commit(self):
            pass

        def rollback(self):
            pass

    for minute in range(5):
        worker.extra_tick(Session(), "fr24", NOW + timedelta(minutes=minute), 15, ["AZU"])
    assert calls == [1]  # once, not five times
    worker.extra_tick(Session(), "fr24", NOW + timedelta(minutes=15), 15, ["AZU"])
    assert calls == [1, 1]  # and again only after the interval
