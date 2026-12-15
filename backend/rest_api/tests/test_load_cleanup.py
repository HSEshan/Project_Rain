"""The load-test cleanup clears the Redis keys of what it deleted, and only those.

`backend/tests/load/seed.py` is a script piped into the rest_api container, so
it is loaded from its path. It is not in the rest_api image, where this skips.
"""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

SEED = Path(__file__).resolve().parents[2] / "tests" / "load" / "seed.py"


def load_seed():
    spec = importlib.util.spec_from_file_location("load_seed", SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(SEED.exists(), "backend/tests is not in this image")
class LoadCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_only_removed_ids_in_bounded_batches(self):
        redis = AsyncMock()
        await load_seed().delete_load_keys(redis, [1, 2], [3, 4], chunk_size=3)
        batches = [call.args for call in redis.delete.await_args_list]
        self.assertEqual([len(batch) for batch in batches], [3, 3, 2])
        self.assertCountEqual(
            [key for batch in batches for key in batch],
            [
                "user:1:grpc_endpoint", "user:1:channels",
                "user:2:grpc_endpoint", "user:2:channels",
                "channel:3:grpc_endpoints", "channel:3:voice_members",
                "channel:4:grpc_endpoints", "channel:4:voice_members",
            ],
        )

    async def test_nothing_removed(self):
        redis = AsyncMock()
        await load_seed().delete_load_keys(redis, [], [])
        redis.delete.assert_not_awaited()
