"""Which topics the gateway holds, and what happens when the bus was lost."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.auth.schemas import CurrentUser
from src.websocket import manager as manager_module
from test_delivery_encoding import RecordingSocket
from test_routing_race import FakeRedis, make_manager


class ManyUsers(FakeRedis):
    """Channels per user, and a count of the reads."""

    def __init__(self, channels):
        super().__init__([])
        self.of = channels
        self.reads = 0

    async def get_user_channel_ids(self, user_id):
        self.reads += 1
        await self._hop()
        return list(self.of[user_id])

    async def query_channels_for_users(self, user_ids):
        self.reads += 1
        found = {u: list(self.of[u]) for u in user_ids}
        await self._hop()
        return found


def user(name):
    return CurrentUser(
        id=name, email="u@example.test", name=name, exp=2**31, session_id=f"s-{name}"
    )


class Topics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = ManyUsers({"ann": ["c1", "c2"], "bob": ["c1"]})
        self.manager = make_manager(self.redis)
        self.bus = self.manager.bus

    async def connect(self, name):
        socket = RecordingSocket()
        self.assertTrue(await self.manager.add_client(user(name), socket))
        return socket

    async def test_held_while_anyone_here_needs_them(self):
        ann = await self.connect("ann")
        await self.connect("bob")
        self.assertEqual(self.bus.topics, {"u:ann", "u:bob", "ch:c1", "ch:c2"})
        await self.manager.remove_client("ann", ann)
        self.assertEqual(self.bus.topics, {"u:bob", "ch:c1"})

    async def test_second_tab_removes_a_missed_kick(self):
        await self.connect("ann")
        await self.connect("bob")
        self.redis.of["ann"] = []
        await self.connect("ann")
        self.assertEqual(set(self.manager.user_mapping.get_channel_user_ids("c1")), {"bob"})
        self.assertNotIn("ch:c2", self.bus.topics)

    async def test_second_tab_cannot_undo_recheck_with_stale_cache(self):
        await self.connect("ann")
        self.redis.of["ann"] = ["new"]
        await self.manager.recheck_memberships()
        with mock.patch.object(self.redis, "get_user_channel_ids", return_value=["c1"]):
            await self.connect("ann")
        self.assertEqual(self.bus.topics, {"u:ann", "ch:new"})

    async def test_a_second_tab_keeps_them(self):
        first = await self.connect("ann")
        await self.connect("ann")
        await self.manager.remove_client("ann", first)
        self.assertEqual(self.bus.topics, {"u:ann", "ch:c1", "ch:c2"})

    async def test_connecting_waits_until_redis_confirms(self):
        # The snapshot is read next, so anything sent after it must arrive
        self.bus.answering.clear()
        connecting = asyncio.create_task(self.connect("ann"))
        await asyncio.sleep(0.02)
        self.assertFalse(connecting.done())
        self.bus.answering.set()
        await asyncio.wait_for(connecting, 1)

    async def test_connecting_gives_up_when_the_bus_does_not_answer(self):
        self.bus.answering.clear()
        with mock.patch.object(manager_module, "SUBSCRIBE_TIMEOUT_SECONDS", 0.01):
            socket = RecordingSocket()
            with self.assertRaises(TimeoutError):
                await self.manager.add_client(user("ann"), socket)
        await self.manager.remove_client("ann", socket)
        self.assertEqual(self.bus.topics, set())

    async def test_leaving_a_channel_as_someone_joins_it_keeps_the_topic(self):
        await self.connect("ann")
        self.redis.of["ann"] = ["c1"]
        self.redis.of["bob"] = ["c1", "c2"]
        await asyncio.gather(self.manager.refresh_user_channels("ann"), self.connect("bob"))
        self.assertEqual(self.bus.topics, {"u:ann", "u:bob", "ch:c1", "ch:c2"})

    async def test_bus_loss_during_channel_subscription_requires_catch_up(self):
        async def ready(*topics):
            if "ch:c1" in topics:
                # The bus restored the old topics, but a join was missed.
                self.redis.of["ann"].append("new")
                self.bus.epoch += 1
                self.manager.catch_up()
                await self.manager._catching_up

        self.bus.ready = ready
        socket = await self.connect("ann")
        await asyncio.sleep(0)
        self.assertEqual(socket.closed_with, 1012)

    async def test_only_sockets_that_missed_events_reconnect(self):
        before = await self.connect("ann")
        self.bus.epoch += 1
        after = await self.connect("bob")
        with mock.patch.object(manager_module, "CATCH_UP_SPREAD_SECONDS", 0):
            self.manager.catch_up()
            await asyncio.wait_for(before._closed.wait(), 1)
            await self.manager._catching_up
        self.assertEqual(before.closed_with, 1012)
        self.assertIsNone(after.closed_with)

    async def test_join_during_connect_reaches_the_new_socket(self):
        read = self.redis.get_user_channel_ids
        refresh = None

        async def join_after_read(user_id):
            nonlocal refresh
            old = await read(user_id)
            if "new" in old:
                return old
            self.redis.of[user_id].append("new")
            # Redis only delivers channels_changed to a subscribed gateway.
            if "u:ann" in self.bus.topics:
                refresh = asyncio.create_task(self.manager.refresh_user_channels(user_id))
            return old

        with mock.patch.object(self.redis, "get_user_channel_ids", join_after_read):
            await self.connect("ann")
        if refresh:
            await refresh
        self.assertIn("ch:new", self.bus.topics)

    async def test_disconnect_during_batch_invalidation_releases_stamp(self):
        ann = await self.connect("ann")
        await self.connect("bob")

        async def invalidate(*users):
            if len(users) == 2:
                await self.manager.remove_client("ann", ann)

        self.redis.delete_user_channels = invalidate
        await self.manager.refresh_users(["ann", "bob"])
        self.assertNotIn("ann", self.manager._stamps)

    async def test_a_change_for_many_people_is_one_read(self):
        await self.connect("ann")
        await self.connect("bob")
        self.redis.of = {"ann": ["c1", "c3"], "bob": ["c3"]}
        self.redis.reads = 0
        await self.manager.refresh_users(["ann", "bob", "not-here"])
        self.assertEqual(self.redis.reads, 1)
        self.assertEqual(self.bus.topics, {"u:ann", "u:bob", "ch:c1", "ch:c3"})

    async def test_a_list_cached_by_a_connect_in_progress_is_dropped_too(self):
        # It read Postgres before the change and saves its list after the first
        # delete. The next connect must not start from that.
        await self.connect("ann")
        await self.connect("bob")
        cached = {}
        query = self.redis.query_channels_for_users

        async def saved_meanwhile(user_ids):
            cached["ann"] = ["old"]
            return await query(user_ids)

        async def delete(*user_ids):
            for user_id in user_ids:
                cached.pop(user_id, None)

        self.redis.query_channels_for_users = saved_meanwhile
        self.redis.delete_user_channels = delete
        await self.manager.refresh_users(["ann", "bob"])
        self.assertEqual(cached, {})

    async def test_one_failed_refresh_does_not_block_the_others(self):
        await self.connect("ann")
        await self.connect("bob")
        self.redis.of = {"ann": ["c3"], "bob": ["c4"]}
        apply = self.manager._apply_channels

        async def failing(user_id, channels):
            if user_id == "ann":
                raise ConnectionError
            await apply(user_id, channels)

        self.manager._apply_channels = failing
        await self.manager.refresh_users(["ann", "bob"])
        self.assertIn("ch:c4", self.bus.topics)

    async def test_a_batch_never_undoes_a_newer_read(self):
        await self.connect("ann")
        await self.connect("bob")
        query = self.redis.query_channels_for_users

        async def slow(user_ids):
            found = await query(user_ids)
            self.redis.of["ann"] = ["c1", "c9"]
            await self.manager.refresh_user_channels("ann")
            return found

        self.redis.query_channels_for_users = slow
        await self.manager.refresh_users(["ann", "bob"])
        self.assertIn("ch:c9", self.bus.topics)


if __name__ == "__main__":
    unittest.main()
