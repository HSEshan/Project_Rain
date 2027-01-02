"""A page reload must not silence the socket that replaces the old one.

A reload is a disconnect and a connect for one user at the same moment, and a
membership change can land in the middle. Each reads the user's channels with an
await, so without the per-user lock an older answer could be applied over a
newer one. Found because a DM call's "left" event never arrived (2026-09-24).

The fake Redis yields on every call, which is what lets them interleave the way
real network round trips do. The last test removes the lock and checks the fake
really does reproduce the bug, so the other tests are known to be able to fail.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.auth.schemas import CurrentUser
from src.websocket.manager import WebsocketManager

USER = "user-1"
CHANNELS = [f"channel-{n}" for n in range(8)]


class FakeRedis:
    """Who is in which channel. Every call yields first."""

    redis = None  # the raw client, which only the limiter and snapshot use

    def __init__(self, channels):
        self.channels = list(channels)

    async def _hop(self):
        await asyncio.sleep(0)

    async def get_user_channel_ids(self, user_id):
        await self._hop()
        return list(self.channels)

    async def query_channels_for_users(self, user_ids):
        return {user_id: await self.get_user_channel_ids(user_id) for user_id in user_ids}

    async def delete_user_channels(self, *user_ids):
        await self._hop()


class FakeBus:
    """The topics asked for. `answering` is Redis confirming them."""

    def __init__(self):
        self.epoch = 0
        self.topics = set()
        self.answering = asyncio.Event()
        self.answering.set()

    def add(self, *topics):
        self.topics.update(topics)

    def discard(self, *topics):
        self.topics.difference_update(topics)

    async def ready(self, *topics):
        await self.answering.wait()


class FakeSocket:
    async def accept(self):
        await asyncio.sleep(0)


def user():
    # Far-future expiry: only the TTL arithmetic reads it
    return CurrentUser(
        id=USER,
        email="someone@example.test",
        name="someone",
        exp=4_102_444_800,
        session_id="laptop",
    )


def make_manager(redis):
    manager = WebsocketManager()
    manager.set_redis_manager(redis)
    manager.set_bus(FakeBus())
    return manager


def routing_problems(manager, expect_sockets):
    """Everything wrong with what USER receives, as readable strings."""
    problems = []
    wanted = {f"u:{USER}", *(f"ch:{channel}" for channel in CHANNELS)}
    if missing := wanted - manager.bus.topics:
        problems.append(f"not subscribed to {sorted(missing)}")
    if set(manager.user_mapping.get_user_channel_ids(USER)) != set(CHANNELS):
        problems.append("wrong channels mapped")
    if manager.clients.get(USER, set()) != expect_sockets:
        problems.append("wrong sockets held")
    return problems


async def reload(manager, old_socket, new_socket):
    """The old tab's close and the new tab's connect, at the same moment."""
    await asyncio.gather(
        manager.remove_client(USER, old_socket),
        manager.add_client(user(), new_socket),
    )


class Reload(unittest.IsolatedAsyncioTestCase):
    async def test_idle_locks_disappear_without_splitting_waiters(self):
        import gc

        manager = make_manager(FakeRedis([]))
        for i in range(100):
            await manager.refresh_user_channels(str(i))
        gc.collect()
        self.assertEqual(len(manager._locks), 0)

        held = manager._lock("user")
        async with held:
            waiter = asyncio.create_task(manager.refresh_user_channels("user"))
            await asyncio.sleep(0)
            self.assertFalse(waiter.done())
            self.assertIs(held, manager._lock("user"))
        del held
        gc.collect()
        self.assertIn("user", manager._locks)
        await waiter

    async def test_a_reload_keeps_every_route(self):
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        old, new = FakeSocket(), FakeSocket()
        await manager.add_client(user(), old)

        await reload(manager, old, new)

        self.assertEqual(routing_problems(manager, {new}), [])

    async def test_connect_first_then_close_keeps_every_route(self):
        """The other order: the new socket's connect starts before the close."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        old, new = FakeSocket(), FakeSocket()
        await manager.add_client(user(), old)

        await asyncio.gather(
            manager.add_client(user(), new),
            manager.remove_client(USER, old),
        )

        self.assertEqual(routing_problems(manager, {new}), [])

    async def test_five_rapid_reloads(self):
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        current = FakeSocket()
        await manager.add_client(user(), current)

        for _ in range(5):
            replacement = FakeSocket()
            await reload(manager, current, replacement)
            current = replacement

        self.assertEqual(routing_problems(manager, {current}), [])

    async def test_a_refresh_during_a_reload_keeps_every_route(self):
        """`channels_changed` can arrive mid-reload; it takes the same lock."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        old, new = FakeSocket(), FakeSocket()
        await manager.add_client(user(), old)

        await asyncio.gather(
            manager.remove_client(USER, old),
            manager.refresh_user_channels(USER),
            manager.add_client(user(), new),
        )

        self.assertEqual(routing_problems(manager, {new}), [])

    async def test_last_socket_closing_leaves_every_topic(self):
        """The lock must not stop a real disconnect from cleaning up."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        only = FakeSocket()
        await manager.add_client(user(), only)

        await manager.remove_client(USER, only)

        self.assertEqual(manager.bus.topics, set())
        self.assertNotIn(USER, manager.clients)

    async def kicked_while_connecting(self, manager, redis):
        """The connect read their channels before the kick, and is slower."""
        read = redis.get_user_channel_ids
        first = True

        async def slow_first(user_id):
            nonlocal first
            channel_ids, slow, first = await read(user_id), first, False
            for _ in range(20 if slow else 0):
                await asyncio.sleep(0)
            return channel_ids

        redis.get_user_channel_ids = slow_first
        connecting = asyncio.create_task(manager.add_client(user(), FakeSocket()))
        while first:
            await asyncio.sleep(0)
        redis.channels = CHANNELS[:1]
        await manager.refresh_user_channels(USER)
        await connecting
        return manager.user_mapping.get_user_channel_ids(USER)

    async def test_a_kick_while_connecting_is_not_undone(self):
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        self.assertEqual(set(await self.kicked_while_connecting(manager, redis)), {CHANNELS[0]})

    async def test_a_kick_between_reading_and_subscribing_is_not_missed(self):
        """Redis keeps nothing, so the event reaches only a gateway that already
        holds the user's topic when it is sent."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        read = redis.get_user_channel_ids
        refreshes = []

        async def kicked_after_read(user_id):
            channel_ids = await read(user_id)
            if redis.channels == CHANNELS:
                redis.channels = CHANNELS[:1]
                if f"u:{USER}" in manager.bus.topics:
                    refreshes.append(asyncio.create_task(manager.refresh_user_channels(USER)))
            return channel_ids

        redis.get_user_channel_ids = kicked_after_read
        await manager.add_client(user(), FakeSocket())
        await asyncio.gather(*refreshes)
        self.assertEqual(manager.user_mapping.get_user_channel_ids(USER), {CHANNELS[0]})

    async def test_the_race_is_real_without_the_lock(self):
        """Without this, the tests above could pass for a reason other than the lock."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        # A fresh lock per call excludes nothing, which is the code before the fix
        manager._lock = lambda user_id: asyncio.Lock()
        self.assertEqual(set(await self.kicked_while_connecting(manager, redis)), set(CHANNELS))


if __name__ == "__main__":
    unittest.main()
