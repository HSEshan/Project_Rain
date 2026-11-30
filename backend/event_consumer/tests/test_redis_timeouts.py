"""The consumer's Redis client times out instead of hanging (review R-L3).

The consumer's main read is `XREADGROUP ... BLOCK`, which holds the socket
silent for the whole BLOCK on an idle stream. The socket timeout must stay
longer than that, or every quiet poll would raise.

    docker compose run --rm --no-deps event_consumer python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import redis_manager as redis_manager_module  # noqa: E402
from src.config import config  # noqa: E402


class RecordingRedis:
    built = []

    def __init__(self, **kwargs):
        type(self).built.append(kwargs)

    async def ping(self):
        return True


class RedisTimeoutTests(unittest.TestCase):
    def test_the_client_is_built_with_timeouts_longer_than_the_block(self):
        RecordingRedis.built = []
        with mock.patch.object(redis_manager_module, "Redis", RecordingRedis):
            asyncio.run(redis_manager_module.RedisManager().connect("redis", 6379, 0))

        self.assertEqual(len(RecordingRedis.built), 1)
        kwargs = RecordingRedis.built[0]
        self.assertEqual(
            kwargs["socket_connect_timeout"],
            redis_manager_module.REDIS_CONNECT_TIMEOUT_SECONDS,
        )
        self.assertGreater(kwargs["socket_timeout"], config.redis_xread_block / 1000)

    def test_the_socket_timeout_clears_any_block(self):
        socket_timeout = redis_manager_module.socket_timeout_seconds
        base = redis_manager_module.REDIS_SOCKET_TIMEOUT_SECONDS
        self.assertEqual(socket_timeout(25), base + 0.025)
        # A long BLOCK still leaves the full margin on top
        self.assertEqual(socket_timeout(30_000), 30 + base)
        self.assertGreaterEqual(socket_timeout(0), base)


if __name__ == "__main__":
    unittest.main()
