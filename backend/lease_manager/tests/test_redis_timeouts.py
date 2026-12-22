"""The lease manager's Redis client times out instead of hanging (review R-L3).

Unlike `test_assignment.py` this imports `src.lease_manager`, so it needs
`redis` and `libs` installed and the service's env (`lease_manager.dev.env`,
or the container). Without them it skips rather than failing the host run.

    cd backend/lease_manager && python -m unittest discover -s tests
"""

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from src import lease_manager as lease_manager_module
except Exception as exc:  # missing env or packages, see the docstring
    lease_manager_module = None
    _import_error = exc


class RecordingRedis:
    built = []

    def __init__(self, **kwargs):
        type(self).built.append(kwargs)

    async def ping(self):
        return True


@unittest.skipIf(
    lease_manager_module is None and not os.getenv("REDIS_HOST"),
    "needs lease_manager's env and packages",
)
class RedisTimeoutTests(unittest.TestCase):
    def test_exhausted_pings_raise_and_close_the_client(self):
        client = mock.AsyncMock()
        client.ping.side_effect = ConnectionError("offline")
        manager = lease_manager_module.LeaseManager()
        with mock.patch.object(lease_manager_module, "Redis", return_value=client), mock.patch(
            "asyncio.sleep", new_callable=mock.AsyncMock
        ) as sleep:
            with self.assertRaises(ConnectionError):
                asyncio.run(manager.connect("unused", 6379, 0))
        self.assertEqual(client.ping.await_count, 5)
        self.assertEqual(sleep.await_count, 4)
        client.aclose.assert_awaited_once()

    def test_the_client_is_built_with_timeouts(self):
        if lease_manager_module is None:
            raise _import_error
        RecordingRedis.built = []

        async def no_shard_check(*_args, **_kwargs):
            return {}

        with mock.patch.object(lease_manager_module, "Redis", RecordingRedis), mock.patch.object(
            lease_manager_module, "register_shard_count", no_shard_check
        ):
            asyncio.run(lease_manager_module.LeaseManager().connect("redis", 6379, 0))

        self.assertEqual(len(RecordingRedis.built), 1)
        kwargs = RecordingRedis.built[0]
        self.assertEqual(
            kwargs["socket_connect_timeout"],
            lease_manager_module.REDIS_CONNECT_TIMEOUT_SECONDS,
        )
        self.assertEqual(
            kwargs["socket_timeout"], lease_manager_module.REDIS_SOCKET_TIMEOUT_SECONDS
        )


if __name__ == "__main__":
    unittest.main()
