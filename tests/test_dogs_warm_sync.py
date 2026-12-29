from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize('counts', [{}, {'NBA': 2}])
def test_warm_sync_uses_existing_today_counts_without_missing_import(monkeypatch, caplog, counts):
    import dogs_tracker as dogs
    from dogs_tracker import store, views
    jobs = []
    def capture_thread(*, target, **kwargs):
        jobs.append(target)
        return SimpleNamespace(start=lambda: None)
    monkeypatch.setattr(dogs.threading, 'Thread', capture_thread)
    monkeypatch.setattr(dogs.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(store, 'connect', Mock(return_value=SimpleNamespace(close=lambda: None)))
    monkeypatch.setattr(views, '_today_sport_counts', lambda: counts)
    monkeypatch.setattr(views, '_today_et', lambda: date(2026, 12, 15))
    sync = Mock(return_value={'inserted': 1})
    monkeypatch.setattr(views, '_maybe_sync', sync)
    dogs.init_app(SimpleNamespace(register_blueprint=Mock()))
    assert len(jobs) == 1
    jobs[0]()
    assert 'warm sync failed' not in caplog.text
    if counts:
        sync.assert_not_called()
    else:
        sync.assert_called_once_with(since='2026-12-15', until='2026-12-15', force=True)
