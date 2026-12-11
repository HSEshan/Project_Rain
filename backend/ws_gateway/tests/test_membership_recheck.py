"""The periodic membership recheck (authz review 2026-12-09, L1).

A gateway learns that someone lost a channel only from a `channels_changed`
event, and that event is best effort. If it is lost, a kicked or banned user
kept receiving the channel's events until their token expired. The reassert
loop now re-reads every connected user's channels from Postgres every few
passes, so a lost event costs at most about a minute.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from redis.exceptions import ConnectionError as RedisConnectionError  # noqa: E402
from src.core import setup  # noqa: E402
from test_routing_race import (  # noqa: E402
    CHANNELS,
    ENDPOINT,
    USER,
    FakeRedis,
    FakeSocket,
    make_manager,
    reload,
    routing_problems,
    user,
)


async def wait_for(condition, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


class Recheck(unittest.IsolatedAsyncioTestCase):
    async def test_a_lost_kick_event_is_caught_by_the_recheck(self):
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        await manager.add_client(user(), FakeSocket())

        # Kicked from a guild's three channels; the event never arrived
        kept, lost = CHANNELS[:5], CHANNELS[5:]
        redis.channels = list(kept)
        self.assertEqual(
            set(manager.user_mapping.get_user_channel_ids(USER)), set(CHANNELS)
        )

        rechecked = await manager.recheck_memberships()

        self.assertEqual(rechecked, 1)
        self.assertEqual(set(manager.user_mapping.get_user_channel_ids(USER)), set(kept))
        for channel in lost:
            self.assertNotIn(ENDPOINT, redis.channel_endpoints.get(channel, set()))
        for channel in kept:
            self.assertIn(ENDPOINT, redis.channel_endpoints[channel])

    async def test_a_recheck_also_picks_up_a_lost_join(self):
        redis = FakeRedis(CHANNELS[:4])
        manager = make_manager(redis)
        await manager.add_client(user(), FakeSocket())
        redis.channels = list(CHANNELS)

        await manager.recheck_memberships()

        self.assertEqual(routing_problems(manager, redis, manager.clients[USER]), [])

    async def test_nobody_connected_means_nothing_to_recheck(self):
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        only = FakeSocket()
        await manager.add_client(user(), only)
        await manager.remove_client(USER, only)

        self.assertEqual(await manager.recheck_memberships(), 0)
        self.assertEqual(redis.channel_endpoints, {})

    async def test_a_recheck_during_a_reload_and_a_reassert_keeps_every_route(self):
        """It takes the same per-user lock, one at a time, so it cannot unroute
        the replacement socket or deadlock with a reassert pass."""
        redis = FakeRedis(CHANNELS)
        manager = make_manager(redis)
        old, new = FakeSocket(), FakeSocket()
        await manager.add_client(user(), old)

        await asyncio.wait_for(
            asyncio.gather(
                reload(manager, old, new),
                manager.recheck_memberships(),
                manager.reassert_routes(),
            ),
            timeout=2,
        )

        self.assertEqual(routing_problems(manager, redis, {new}), [])


class LoopFake:
    """Stands in for the websocket manager, counting both kinds of pass."""

    def __init__(self, reassert_failures=0, recheck_failures=0):
        self.clients = {}
        self.reasserts = 0
        self.rechecks = 0
        self.reassert_failures = reassert_failures
        self.recheck_failures = recheck_failures

    async def reassert_routes(self):
        self.reasserts += 1
        if self.reassert_failures:
            self.reassert_failures -= 1
            raise RedisConnectionError("Connection refused")

    async def recheck_memberships(self):
        self.rechecks += 1
        if self.recheck_failures:
            self.recheck_failures -= 1
            raise RuntimeError("database unavailable")
        return 0


class Loop(unittest.IsolatedAsyncioTestCase):
    async def run_loop(self, fake, until, **kwargs):
        with mock.patch.object(setup, "websocket_manager", fake):
            task = asyncio.create_task(setup.reassert_loop(interval=0.005, **kwargs))
            await wait_for(until)
            self.assertFalse(task.done())
            await setup.stop_tasks(task)

    async def test_recheck_runs_every_nth_pass(self):
        fake = LoopFake()
        await self.run_loop(fake, lambda: fake.reasserts >= 6, recheck_every=3)
        self.assertEqual(fake.rechecks, fake.reasserts // 3)

    async def test_a_failed_reassert_does_not_skip_the_recheck(self):
        fake = LoopFake(reassert_failures=100)
        await self.run_loop(fake, lambda: fake.rechecks >= 2, recheck_every=1)

    async def test_a_failed_recheck_does_not_end_the_loop(self):
        fake = LoopFake(recheck_failures=3)
        await self.run_loop(fake, lambda: fake.rechecks >= 5, recheck_every=1)

    async def test_zero_turns_the_recheck_off(self):
        fake = LoopFake()
        await self.run_loop(fake, lambda: fake.reasserts >= 4, recheck_every=0)
        self.assertEqual(fake.rechecks, 0)

    def test_the_default_recheck_bounds_exposure_to_about_a_minute(self):
        self.assertGreaterEqual(setup.MEMBERSHIP_RECHECK_EVERY, 1)
        self.assertLessEqual(
            setup.MEMBERSHIP_RECHECK_EVERY * setup.REASSERT_INTERVAL_SECONDS, 60
        )


if __name__ == "__main__":
    unittest.main()
