"""The gateway's subscriber, on the real redis-py and an in-memory Redis."""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_redis import FakeRedis, until
from libs.event.bus import FanoutBus
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff


class Bus(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = FakeRedis()
        self.restored = 0
        self.bus = self.new_bus()
        self.start(self.bus)

    def new_bus(self, **options):
        def restored():
            self.restored += 1

        options = {"ping_every": 0.02, "retry_after": 0.001, **options}
        client = self.server.client(retry=Retry(NoBackoff(), 0), socket_timeout=0.05)
        return FanoutBus(client, restored, **options)

    def start(self, bus):
        task = asyncio.create_task(bus.run())
        self.addAsyncCleanup(self.stop, task)
        return task

    async def stop(self, task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def join(self, *topics, bus=None):
        bus = bus or self.bus
        bus.add(*topics)
        await asyncio.wait_for(bus.ready(*topics), 1)

    async def test_ready_waits_for_redis(self):
        await self.join("u:1")
        self.server.silent = True
        self.bus.add("ch:1")
        waiting = asyncio.create_task(self.bus.ready("ch:1"))
        await asyncio.sleep(0.01)
        self.assertFalse(waiting.done())
        self.server.silent = False
        self.server.drop_all()
        await asyncio.wait_for(waiting, 1)
        self.assertEqual(self.server.publish("ch:1", "x"), 1)

    async def test_ready_means_every_topic_at_the_same_moment(self):
        await self.join("ch:1")
        self.server.silent = True
        self.bus.add("ch:2")
        waiting = asyncio.create_task(self.bus.ready("ch:1", "ch:2"))
        await asyncio.sleep(0.005)
        self.server.silent = False
        self.server.drop_all()
        await asyncio.wait_for(waiting, 1)
        self.assertTrue(all(e.is_set() for e in self.bus._wanted.values()))

    async def test_a_drop_restores_every_topic_and_says_so_once(self):
        await self.join("ch:1", "u:1")
        self.assertEqual((self.restored, self.bus.epoch), (0, 0))
        self.server.drop_all()
        await until(lambda: self.restored)
        self.assertEqual(self.server.live[0].channels, {b"ch:1", b"u:1"})
        await asyncio.sleep(0.03)
        self.assertEqual((self.restored, self.bus.epoch), (1, 1))

    async def test_a_topic_dropped_during_an_outage_stays_dropped(self):
        await self.join("ch:1", "ch:2")
        self.server.up = False
        self.server.drop_all()
        await until(lambda: self.bus.epoch)
        self.bus.discard("ch:2")
        self.server.up = True
        await until(lambda: self.restored)
        self.assertEqual(self.server.live[0].channels, {b"ch:1"})

    async def test_a_topic_taken_back_during_an_outage_is_not_ready(self):
        # A page reload: the last socket goes and comes back while the bus is
        # away. What the old connection confirmed says nothing about the next.
        await self.join("u:1")
        self.server.up = False
        self.server.drop_all()
        await until(lambda: self.bus.epoch)
        self.bus.discard("u:1")
        self.bus.add("u:1")
        waiting = asyncio.create_task(self.bus.ready("u:1"))
        await asyncio.sleep(0.02)
        self.assertFalse(waiting.done())
        self.server.up = True
        await asyncio.wait_for(waiting, 1)
        self.assertEqual(self.server.live[0].channels, {b"u:1"})

    async def test_confirmations_expire_before_slow_disconnect(self):
        bus = self.new_bus()
        closing = asyncio.Event()
        release = asyncio.Event()
        pubsub = bus.client.pubsub()
        close = pubsub.aclose

        async def slow_close():
            closing.set()
            await release.wait()
            await close()

        pubsub.aclose = slow_close
        bus.client.pubsub = lambda: pubsub
        task = self.start(bus)
        try:
            await self.join("u:1", bus=bus)
            self.server.drop_all()
            await asyncio.wait_for(closing.wait(), 1)
            self.assertFalse(bus._wanted["u:1"].is_set())
        finally:
            release.set()
            await self.stop(task)

    async def test_a_silent_peer_is_replaced(self):
        await self.join("ch:1")
        self.server.silent = True
        await until(lambda: len(self.server.links) > 1)
        self.server.silent = False
        await until(lambda: self.restored)

    async def test_a_handler_may_subscribe(self):
        # channels_changed arrives, and the handler joins the new channel
        await self.join("u:1")
        self.server.publish("u:1", "channels_changed")
        self.assertEqual(await self.bus.messages.get(), b"channels_changed")
        await self.join("ch:new")
        self.assertEqual(self.server.publish("ch:new", "first"), 1)

    async def test_two_gateways_both_get_one_users_events(self):
        # The routing key held one gateway per user, and the last one won
        other = self.new_bus()
        task = self.start(other)
        await self.join("u:1")
        await self.join("u:1", bus=other)
        self.assertEqual(self.server.publish("u:1", "x"), 2)
        await self.stop(task)
        await until(lambda: len(self.server.live) == 1)
        self.assertEqual(self.server.publish("u:1", "y"), 1)

    async def test_leaving_and_joining_ends_subscribed_however_it_interleaves(self):
        for pause in (0, 1, 2, 3, 5):
            await self.join("ch:1")
            self.bus.discard("ch:1")
            for _ in range(pause):
                await asyncio.sleep(0)
            await self.join("ch:1")
            self.assertEqual(self.server.publish("ch:1", "x"), 1)
            self.bus.discard("ch:1")
            await until(lambda: self.server.publish("ch:1", "x") == 0)

    async def test_falling_behind_counts_as_a_loss(self):
        slow = self.new_bus(queue_size=2)
        self.start(slow)
        await self.join("ch:1", bus=slow)
        for n in range(3):
            self.server.publish("ch:1", str(n))
        await until(lambda: self.restored)
        self.assertEqual(slow.epoch, 1)


if __name__ == "__main__":
    unittest.main()
