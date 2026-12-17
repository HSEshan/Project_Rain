"""A Redis error in the heartbeat does not end the consumer (review R2-L1).

`heartbeat_loop` is gathered with `consume_loop`, so an exception escaping it
exits the process. With the 5 s socket timeout a slow Redis raises
`TimeoutError` instead of hanging, and that must be logged and survived.

    docker compose run --rm --no-deps event_consumer python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import stream_consumer as stream_consumer_module  # noqa: E402


class FlakyRedisManager:
    """Fails the first heartbeats, then stops the consumer on the next one."""

    def __init__(self, consumer, failures):
        self.consumer = consumer
        self.failures = list(failures)
        self.calls = 0

    async def send_heartbeat(self, consumer_id, ttl):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        self.consumer.running = False


class HeartbeatLoopTests(unittest.TestCase):
    def test_redis_errors_are_logged_and_the_loop_keeps_beating(self):
        consumer = stream_consumer_module.RedisStreamConsumer("consumer-1")
        manager = FlakyRedisManager(
            consumer, [RedisTimeoutError("slow"), RedisConnectionError("gone")]
        )
        consumer.set_redis_manager(manager)

        async def no_sleep(_):
            return None

        with mock.patch.object(stream_consumer_module.asyncio, "sleep", no_sleep):
            # Raises (and fails the test) if an error escapes the loop.
            asyncio.run(asyncio.wait_for(consumer.heartbeat_loop(), timeout=2))

        self.assertEqual(manager.calls, 3)


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_heartbeat_transaction(self):
        from src.redis_manager import RedisManager, RediKeys

        manager = RedisManager()
        manager.redis = mock.Mock(set=mock.AsyncMock())
        pipe = manager.redis.pipeline.return_value
        pipe.execute = mock.AsyncMock()
        await manager.send_heartbeat("c", ttl=15)
        manager.redis.pipeline.assert_called_once_with(transaction=True)
        pipe.sadd.assert_called_once_with(RediKeys.event_consumers(), "c")
        pipe.set.assert_called_once_with(RediKeys.heartbeat("c"), "alive", ex=15)
        pipe.execute.assert_awaited_once()

    async def test_missing_group(self):
        from redis.exceptions import ResponseError
        from src.redis_manager import RedisManager
        from src.stream_worker import StreamWorker

        for claim in (True, False):
            manager = RedisManager()
            manager.redis = mock.AsyncMock()
            worker = StreamWorker("s", "c", None, None, manager)
            missing = ResponseError("NOGROUP missing")
            manager.redis.xautoclaim.side_effect = [missing if claim else ("0-0", [])]
            if not claim:
                manager.redis.xgroup_create.side_effect = ResponseError("BUSYGROUP exists")

            async def read(**kwargs):
                if not claim and manager.redis.xreadgroup.await_count == 1:
                    raise missing
                worker.running = False
                return []

            manager.redis.xreadgroup.side_effect = read
            await asyncio.wait_for(worker._read_and_process_stream(), 1.5)
            manager.redis.xgroup_create.assert_awaited_once_with(
                "s", "grpc_group", id="0-0", mkstream=True
            )

    async def test_unregister_waits_for_last_heartbeat(self):
        consumer = stream_consumer_module.RedisStreamConsumer("c")
        manager = mock.AsyncMock()
        consumer.set_redis_manager(manager)
        consumer.connection_pool = mock.AsyncMock()
        consumer.grpc_endpoint_cache = mock.AsyncMock()
        started = asyncio.Event()
        release = asyncio.Event()
        order = []

        async def heartbeat(*args, **kwargs):
            started.set()
            await release.wait()
            order.append("beat")

        async def unregister(*args):
            order.append("remove")

        manager.send_heartbeat.side_effect = heartbeat
        manager.unregister_consumer.side_effect = unregister
        beat = asyncio.create_task(consumer.heartbeat_loop())
        await asyncio.wait_for(started.wait(), 1)
        stop = asyncio.create_task(consumer.stop())
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(stop, 1)
        beat.cancel()
        await asyncio.gather(beat, return_exceptions=True)
        self.assertEqual(order, ["beat", "remove"])


if __name__ == "__main__":
    unittest.main()
