import asyncio
import unittest
from unittest import mock

from libs import sessions
from libs.sessions import is_revoked, mark_revoked, relist, revoked_among
from redis.exceptions import ConnectionError as RedisConnectionError


class FakeRedis:
    def __init__(self):
        self.keys = {}

    async def set(self, key, value, ex):
        self.keys[key] = ex

    async def exists(self, key):
        return int(key in self.keys)

    async def mget(self, keys):
        return [self.keys.get(key) for key in keys]

    def pipeline(self, transaction):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.commands = []

    def set(self, key, value, ex, nx):
        self.commands.append((key, ex))

    async def execute(self):
        done = []
        for key, ex in self.commands:
            done.append(None if key in self.redis.keys else True)
            self.redis.keys.setdefault(key, ex)
        return done


class BrokenRedis:
    async def set(self, *args, **kwargs):
        raise RedisConnectionError("down")

    exists = mget = set


class HangingRedis:
    async def exists(self, *args, **kwargs):
        await asyncio.Event().wait()

    set = mget = exists


class RevocationList(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_ended_session_is_revoked_and_only_for_a_while(self):
        redis = FakeRedis()
        await mark_revoked(redis, "laptop", 3660)
        self.assertTrue(await is_revoked(redis, "laptop"))
        self.assertFalse(await is_revoked(redis, "phone"))
        self.assertEqual(list(redis.keys.values()), [3660])

    async def test_a_token_that_names_no_session_is_not_revoked(self):
        self.assertFalse(await is_revoked(FakeRedis(), None))

    async def test_without_redis_nobody_is_signed_out_and_nothing_raises(self):
        for redis in (None, BrokenRedis()):
            await mark_revoked(redis, "laptop", 60)
            self.assertFalse(await is_revoked(redis, "laptop"))
            self.assertEqual(await revoked_among(redis, {"laptop"}), set())

    async def test_many_sessions_are_checked_in_several_reads(self):
        redis = FakeRedis()
        await mark_revoked(redis, "s7", 60)
        with mock.patch.object(sessions, "CHECK_CHUNK", 3):
            found = await revoked_among(redis, {f"s{n}" for n in range(10)})
        self.assertEqual(found, {"s7"})

    async def test_relisting_adds_what_is_missing_and_leaves_the_rest(self):
        redis = FakeRedis()
        await mark_revoked(redis, "laptop", 3660)
        self.assertEqual(await relist(redis, {"laptop": 10, "phone": 20}), 1)
        self.assertEqual(sorted(redis.keys.values()), [20, 3660])
        self.assertEqual(await relist(redis, {}), 0)

    async def test_a_redis_that_hangs_is_not_waited_for(self):
        with (
            mock.patch.object(sessions, "CHECK_TIMEOUT_SECONDS", 0.01),
            mock.patch.object(sessions, "MARK_TIMEOUT_SECONDS", 0.01),
        ):
            async with asyncio.timeout(1):
                self.assertFalse(await is_revoked(HangingRedis(), "laptop"))
                self.assertEqual(await revoked_among(HangingRedis(), {"a"}), set())
                await mark_revoked(HangingRedis(), "laptop", 60)


if __name__ == "__main__":
    unittest.main()
