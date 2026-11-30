"""rest_api must not stay without Redis because Redis was late at boot.

Review finding L4 (2026-11-28). `connect()` swallowed a failed first connect
and left `redis` None, and nothing tried again: until the next restart every
rate limit failed open (`libs.rate_limit` allows when it has no client) and
every REST-originated realtime event was dropped. Now the publisher retries in
the background with a capped backoff, and `/health` says it is degraded.
"""

import asyncio

import pytest
from src.realtime import publisher as publisher_module
from src.realtime.publisher import RealtimePublisher
from tests.service_db import run


class FlakyRedis:
    """Stands in for redis.asyncio.Redis. Refuses the first `down_for` pings."""

    down_for = 0
    pings = 0
    closed = 0

    def __init__(self, **_kwargs):
        pass

    async def ping(self):
        type(self).pings += 1
        if type(self).pings <= type(self).down_for:
            raise ConnectionError("Connection refused")
        return True

    async def aclose(self):
        type(self).closed += 1


@pytest.fixture()
def flaky(monkeypatch):
    FlakyRedis.pings = 0
    FlakyRedis.closed = 0
    monkeypatch.setattr(publisher_module, "Redis", FlakyRedis)
    monkeypatch.setattr(publisher_module, "RECONNECT_INITIAL_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(publisher_module, "RECONNECT_MAX_DELAY_SECONDS", 0.02)
    shard_counts = []

    async def record_shard_count(redis, service, count):
        shard_counts.append(service)
        return {}

    monkeypatch.setattr(publisher_module, "register_shard_count", record_shard_count)
    return shard_counts


async def until(condition, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.005)


def test_up_at_boot_connects_without_a_retry_task(flaky):
    async def scenario():
        FlakyRedis.down_for = 0
        publisher = RealtimePublisher()
        await publisher.start()
        assert publisher.available
        assert publisher._reconnect_task is None
        assert flaky == ["rest_api"]
        await publisher.disconnect()

    run(scenario())


def test_down_at_boot_comes_up_in_the_background(flaky):
    async def scenario():
        FlakyRedis.down_for = 3
        publisher = RealtimePublisher()
        await publisher.start()
        # Startup did not wait for Redis
        assert not publisher.available
        assert publisher.redis is None

        await until(lambda: publisher.available)
        assert FlakyRedis.pings == 4
        assert publisher.redis is not None
        # Every client that failed its ping was closed, not leaked
        assert FlakyRedis.closed == 3
        assert flaky == ["rest_api"]
        await publisher.disconnect()

    run(scenario())


def test_events_dropped_while_down_flow_once_up(flaky):
    async def scenario():
        FlakyRedis.down_for = 2
        publisher = RealtimePublisher()
        await publisher.start()
        sent = []

        class Recording:
            async def publish_many(self, events):
                sent.extend(events)

        await publisher.publish(object())
        assert sent == []

        await until(lambda: publisher.available)
        publisher.publisher = Recording()
        event = object()
        await publisher.publish(event)
        assert sent == [event]
        await publisher.disconnect()

    run(scenario())


def test_shutdown_stops_the_retry(flaky):
    async def scenario():
        FlakyRedis.down_for = 10**9
        publisher = RealtimePublisher()
        await publisher.start()
        await until(lambda: FlakyRedis.pings >= 2)
        task = publisher._reconnect_task

        await publisher.disconnect()
        assert task.done()
        assert publisher._reconnect_task is None
        pings = FlakyRedis.pings
        await asyncio.sleep(0.05)
        assert FlakyRedis.pings == pings
        assert not publisher.available

    run(scenario())


def test_the_client_is_built_with_timeouts(monkeypatch):
    """Review R-L3: a hung Redis must time out, not hang the request, so the
    rate limiter and the publisher get to fail open."""
    built = []

    class RecordingRedis(FlakyRedis):
        def __init__(self, **kwargs):
            built.append(kwargs)

    monkeypatch.setattr(publisher_module, "Redis", RecordingRedis)

    async def no_shard_check(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(publisher_module, "register_shard_count", no_shard_check)
    RecordingRedis.down_for = 0
    publisher = RealtimePublisher()
    assert run(publisher.connect()) is True
    assert built[0]["socket_connect_timeout"] == publisher_module.REDIS_CONNECT_TIMEOUT_SECONDS
    assert built[0]["socket_timeout"] == publisher_module.REDIS_SOCKET_TIMEOUT_SECONDS
    assert 0 < built[0]["socket_connect_timeout"] <= built[0]["socket_timeout"]
    run(publisher.disconnect())
