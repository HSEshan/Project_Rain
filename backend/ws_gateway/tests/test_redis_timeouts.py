"""The gateway's Redis client times out instead of hanging (review R-L3).

A Redis that hangs, rather than refusing connections, used to block the
connect and every command forever, before the rate limiter or the routing
calls could fail open. The client is now built with connect and socket
timeouts. The gateway issues no blocking reads (no XREAD BLOCK, no pub/sub),
so a short socket timeout cannot cut off a legitimate wait.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.redis import redis_manager as redis_manager_module  # noqa: E402


class RecordingRedis:
    built = []

    def __init__(self, **kwargs):
        type(self).built.append(kwargs)

    async def ping(self):
        return True


class RedisTimeoutTests(unittest.TestCase):
    def test_the_client_is_built_with_timeouts(self):
        RecordingRedis.built = []

        async def no_shard_check(*_args, **_kwargs):
            return {}

        with mock.patch.object(redis_manager_module, "Redis", RecordingRedis), mock.patch.object(
            redis_manager_module, "register_shard_count", no_shard_check
        ):
            manager = redis_manager_module.RedisManager()
            asyncio.run(manager.connect("redis", 6379, 0))

        self.assertEqual(len(RecordingRedis.built), 1)
        kwargs = RecordingRedis.built[0]
        self.assertEqual(
            kwargs["socket_connect_timeout"],
            redis_manager_module.REDIS_CONNECT_TIMEOUT_SECONDS,
        )
        self.assertEqual(
            kwargs["socket_timeout"], redis_manager_module.REDIS_SOCKET_TIMEOUT_SECONDS
        )
        self.assertGreater(kwargs["socket_connect_timeout"], 0)
        self.assertGreater(kwargs["socket_timeout"], 0)


if __name__ == "__main__":
    unittest.main()
