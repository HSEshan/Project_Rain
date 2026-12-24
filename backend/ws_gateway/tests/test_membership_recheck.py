"""The periodic membership recheck (authz review 2026-12-09, L1).

A gateway learns that someone lost a channel only from a `channels_changed`
event, and that event is best effort. If it is lost, a kicked or banned user
kept receiving the channel's events until their token expired. `recheck_loop`
now re-reads every connected user's channels from Postgres once a minute, in
its own task, so a lost event costs at most about a minute and a slow recheck
can never hold up the route writes in `reassert_loop`.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import setup  # noqa: E402
from src.websocket import manager as manager_module  # noqa: E402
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
from src.auth.models import CurrentUser  # noqa: E402


class DbFakeRedis(FakeRedis):
    """Adds the recheck's one-query read, and counts what touches the cache.

    `db` is what Postgres holds; `channels` (the parent's) is what a refresh
    or a connect reads, which is the cache or Postgres in the real thing.
    """

    def __init__(self, channels):
        super().__init__(channels)
        self.db: dict[str, list[str]] = {}
        self.queries: list[list[str]] = []
        self.cache_deletes = 0
        self.hold_query: asyncio.Event | None = None
        self.query_started = asyncio.Event()

    async def delete_user_channels(self, user_id):
        self.cache_deletes += 1
        await super().delete_user_channels(user_id)

    async def query_channels_for_users(self, user_ids):
        self.queries.append(list(user_ids))
        self.query_started.set()
        if self.hold_query is not None:
            await self.hold_query.wait()
        await self._hop()
        return {u: list(self.db.get(u, self.channels)) for u in user_ids}


def other(n):
    return CurrentUser(
        id=f"user-{n}", email=f"u{n}@example.test", name=f"u{n}", exp=4_102_444_800,
        session_id="laptop",
    )


class Recheck(unittest.IsolatedAsyncioTestCase):
    async def test_a_lost_kick_event_is_caught_by_the_recheck(self):
        redis = DbFakeRedis(CHANNELS)
        manager = make_manager(redis)
        await manager.add_client(user(), FakeSocket())

        # Kicked from a guild's three channels; the event never arrived
        kept, lost = CHANNELS[:5], CHANNELS[5:]
        redis.db[USER] = list(kept)

        rechecked = await manager.recheck_memberships()

        self.assertEqual(rechecked, 1)
        self.assertEqual(set(manager.user_mapping.get_user_channel_ids(USER)), set(kept))
        for channel in lost:
            self.assertNotIn(ENDPOINT, redis.channel_endpoints.get(channel, set()))
        for channel in kept:
            self.assertIn(ENDPOINT, redis.channel_endpoints[channel])

    async def test_a_recheck_also_picks_up_a_lost_join(self):
        redis = DbFakeRedis(CHANNELS[:4])
        manager = make_manager(redis)
        await manager.add_client(user(), FakeSocket())
        redis.db[USER] = list(CHANNELS)

        await manager.recheck_memberships()

        self.assertEqual(routing_problems(manager, redis, manager.clients[USER]), [])

    async def test_one_query_per_chunk_and_the_cache_is_left_alone(self):
        redis = DbFakeRedis(CHANNELS[:2])
        manager = make_manager(redis)
        for n in range(5):
            await manager.add_client(other(n), FakeSocket())

        with mock.patch.object(manager_module, "RECHECK_QUERY_CHUNK", 2):
            rechecked = await manager.recheck_memberships()

        self.assertEqual(rechecked, 5)
        self.assertEqual([len(q) for q in redis.queries], [2, 2, 1])
        self.assertEqual(redis.cache_deletes, 0)

    async def test_nobody_connected_means_no_query(self):
        redis = DbFakeRedis(CHANNELS)
        manager = make_manager(redis)
        only = FakeSocket()
        await manager.add_client(user(), only)
        await manager.remove_client(USER, only)

        self.assertEqual(await manager.recheck_memberships(), 0)
        self.assertEqual(redis.queries, [])
        self.assertEqual(redis.channel_endpoints, {})

    async def test_a_refresh_after_the_query_wins_over_the_older_read(self):
        """The query runs with no lock held. A `channels_changed` refresh that
        lands while it is in flight has fresher data, so the recheck must not
        undo the join it just applied."""
        redis = DbFakeRedis(CHANNELS[:4])
        manager = make_manager(redis)
        await manager.add_client(user(), FakeSocket())
        redis.db[USER] = list(CHANNELS[:4])  # what the recheck will read
        redis.hold_query = asyncio.Event()

        recheck = asyncio.create_task(manager.recheck_memberships())
        await redis.query_started.wait()
        redis.channels = list(CHANNELS)  # joined a guild; the event arrives
        await manager.refresh_user_channels(USER)
        redis.hold_query.set()

        self.assertEqual(await recheck, 0)
        self.assertEqual(routing_problems(manager, redis, manager.clients[USER]), [])

    async def test_one_users_error_does_not_end_the_pass(self):
        redis = DbFakeRedis(CHANNELS)
        manager = make_manager(redis)
        for n in range(3):
            await manager.add_client(other(n), FakeSocket())
        for n in range(3):
            redis.db[f"user-{n}"] = CHANNELS[:2]

        real_apply = manager._apply_channels

        async def apply(user_id, channel_ids, periodic=False):
            if user_id == "user-0":
                raise ConnectionError("redis went away")
            await real_apply(user_id, channel_ids, periodic)

        with mock.patch.object(manager, "_apply_channels", apply):
            self.assertEqual(await manager.recheck_memberships(), 2)
        self.assertEqual(
            set(manager.user_mapping.get_user_channel_ids("user-2")), set(CHANNELS[:2])
        )

    async def test_a_recheck_during_a_reload_and_a_reassert_keeps_every_route(self):
        redis = DbFakeRedis(CHANNELS)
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


async def wait_for(condition, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


class LoopFake:
    def __init__(self, failures=0, block=False):
        self.clients = {}
        self.rechecks = 0
        self.reasserts = 0
        self.failures = failures
        self.release = asyncio.Event()
        if not block:
            self.release.set()

    async def recheck_sessions(self):
        pass

    async def recheck_memberships(self):
        self.rechecks += 1
        if self.failures:
            self.failures -= 1
            raise RuntimeError("database unavailable")
        await self.release.wait()
        return 0

    async def reassert_routes(self):
        self.reasserts += 1


class Loop(unittest.IsolatedAsyncioTestCase):
    async def test_a_failed_recheck_does_not_end_the_loop(self):
        fake = LoopFake(failures=3)
        with mock.patch.object(setup, "websocket_manager", fake):
            task = asyncio.create_task(setup.recheck_loop(interval=0.005))
            await wait_for(lambda: fake.rechecks >= 5)
            self.assertFalse(task.done())
            await setup.stop_tasks(task)

    async def test_a_stuck_recheck_does_not_hold_up_route_writes(self):
        """Review of 2026-12-11, Medium: inside the reassert loop a slow
        recheck let `user:{id}:grpc_endpoint` (90 s TTL) expire."""
        fake = LoopFake(block=True)
        with mock.patch.object(setup, "websocket_manager", fake):
            recheck = asyncio.create_task(setup.recheck_loop(interval=0.005))
            reassert = asyncio.create_task(setup.reassert_loop(interval=0.005))
            await wait_for(lambda: fake.rechecks == 1 and fake.reasserts >= 5)
            await setup.stop_tasks(recheck, reassert)
        self.assertEqual(fake.rechecks, 1, "the first recheck never finished")

    def test_the_recheck_bounds_exposure_to_about_a_minute(self):
        self.assertLessEqual(setup.MEMBERSHIP_RECHECK_INTERVAL_SECONDS, 60)


if __name__ == "__main__":
    unittest.main()
