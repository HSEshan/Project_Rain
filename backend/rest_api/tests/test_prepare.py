"""One copy of the API prepares the database itself; several leave it to a job."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from src import prepare
from src.core import lifecycle


@pytest.fixture
def startup(monkeypatch):
    calls = Mock()
    for name in ("wait_for_database", "run_migrations", "wait_for_schema", "seed_demo_account"):
        mock = AsyncMock()
        monkeypatch.setattr(lifecycle, name, mock)
        calls.attach_mock(mock, name)
    monkeypatch.setattr(lifecycle.realtime_publisher, "start", AsyncMock())
    monkeypatch.setattr("src.media.storage.check_media_writable", Mock())
    monkeypatch.setattr(lifecycle.settings, "DEMO_ENABLED", True)

    def run(prepares: bool) -> list[str]:
        monkeypatch.setattr(lifecycle.settings, "PREPARE_ON_START", prepares)
        asyncio.run(lifecycle.startup_event())
        return [call[0] for call in calls.mock_calls]

    return run


def test_one_copy_migrates_and_seeds_the_demo(startup):
    assert startup(True) == ["wait_for_database", "run_migrations", "seed_demo_account"]


def test_a_new_replica_never_resets_the_demo_or_migrates(startup):
    assert startup(False) == ["wait_for_database", "wait_for_schema"]


def test_a_replica_does_not_serve_an_old_schema(monkeypatch):
    monkeypatch.setattr(prepare, "at_head", AsyncMock(return_value=False))
    monkeypatch.setattr(prepare.asyncio, "sleep", AsyncMock())
    with pytest.raises(RuntimeError, match="prepare job"):
        asyncio.run(prepare.wait_for_schema(None))


def test_a_replica_starts_once_the_job_is_done(monkeypatch):
    monkeypatch.setattr(prepare, "at_head", AsyncMock(side_effect=[False, False, True]))
    monkeypatch.setattr(prepare.asyncio, "sleep", AsyncMock())
    asyncio.run(prepare.wait_for_schema(None))


def test_schema_ready_during_last_second_allows_startup(monkeypatch):
    monkeypatch.setattr(prepare, "at_head", AsyncMock(side_effect=[False, True]))
    sleep = AsyncMock()
    monkeypatch.setattr(prepare.asyncio, "sleep", sleep)
    asyncio.run(prepare.wait_for_schema(None, seconds=1))
    sleep.assert_awaited_once_with(1)
