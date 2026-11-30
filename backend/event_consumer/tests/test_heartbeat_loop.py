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


if __name__ == "__main__":
    unittest.main()
