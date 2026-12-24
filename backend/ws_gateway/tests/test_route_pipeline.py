"""Routing writes are pipelined, and reassert runs beside the heartbeat (Phase 23).

`_register` and `reassert_routes` used to make one sequential Redis call per
channel. At 10,000 users with 30 channels each a reassert pass was ~310k round
trips, longer than its 30 s interval, and it ran inside the heartbeat loop, so
a busy gateway stopped refreshing its 15 s heartbeat and could be pruned as
dead. These tests pin the three halves of the fix:

- round trips grow with the number of pipeline chunks, not of channels, and the
  pipelines send exactly the keys, values and TTLs the single calls did;
- a reassert pass never keeps a user locked while it waits on someone else, and
  a failed pass leaves nobody locked;
- the heartbeat keeps beating while a pass is slow, and neither loop dies on a
  Redis error.

The Redis client is a recorder rather than fakeredis (not a dependency here):
`RedisManager` is the real one, so what is checked is what it would send.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from libs.rediskeys import RediKeys  # noqa: E402
from redis.exceptions import ConnectionError as RedisConnectionError  # noqa: E402
from redis.exceptions import TimeoutError as RedisTimeoutError  # noqa: E402
from src.auth.models import CurrentUser  # noqa: E402
from src.core import setup  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.redis.redis_manager import ROUTE_PIPELINE_CHUNK, RedisManager  # noqa: E402
from src.websocket.manager import USER_ROUTE_TTL_SECONDS, WebsocketManager  # noqa: E402

ENDPOINT = "gateway-1:6000"


class RecordingPipeline:
    def __init__(self, client, transaction):
        self.client = client
        self.transaction = transaction
        self.queued = []

    def _queue(self, *command):
        self.queued.append(command)
        return self

    def setex(self, key, ttl, value):
        return self._queue("setex", key, ttl, value)

    def sadd(self, key, *members):
        return self._queue("sadd", key, *members)

    def srem(self, key, *members):
        return self._queue("srem", key, *members)

    async def execute(self):
        await self.client._round_trip(self)
        commands, self.queued = self.queued, []
        for command in commands:
            self.client._apply(command)
        return [1] * len(commands)


class RecordingRedis:
    """The few commands routing uses. Records every command and counts round
    trips: one per direct call, one per pipeline `execute`."""

    def __init__(self, user_channels=None):
        self.commands: list[tuple] = []
        self.round_trips = 0
        self.pipeline_sizes: list[int] = []
        self.transactions: list[bool] = []
        self.user_keys: dict[str, tuple[int, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.user_channels = user_channels or {}
        # Raise this on the Nth pipeline execute (1-based), once
        self.fail_on_execute: int | None = None
        self.executes = 0
        # Set to make every pipeline execute wait until it is set
        self.gate: asyncio.Event | None = None

    def pipeline(self, transaction=True):
        self.transactions.append(transaction)
        return RecordingPipeline(self, transaction)

    async def _round_trip(self, pipe):
        self.executes += 1
        if self.gate is not None:
            await self.gate.wait()
        await asyncio.sleep(0)
        if self.fail_on_execute == self.executes:
            self.fail_on_execute = None
            # Partly applied, as a real non-transactional pipeline can be
            for command in pipe.queued[: len(pipe.queued) // 2]:
                self._apply(command)
            pipe.queued = []
            raise RedisTimeoutError("Timeout reading from socket")
        self.round_trips += 1
        self.pipeline_sizes.append(len(pipe.queued))

    def _apply(self, command):
        self.commands.append(command)
        name, key, *rest = command
        if name == "setex":
            ttl, value = rest
            self.user_keys[key] = (ttl, value)
        elif name == "sadd":
            self.sets.setdefault(key, set()).update(rest)
        elif name == "srem":
            members = self.sets.get(key, set())
            members.difference_update(rest)
            if not members:
                self.sets.pop(key, None)

    async def _direct(self, *command):
        self.round_trips += 1
        await asyncio.sleep(0)
        self._apply(command)

    async def setex(self, key, ttl, value):
        await self._direct("setex", key, ttl, value)

    async def sadd(self, key, *members):
        await self._direct("sadd", key, *members)

    async def srem(self, key, *members):
        await self._direct("srem", key, *members)

    async def exists(self, key):
        self.round_trips += 1
        return int(key in self.user_channels)

    async def smembers(self, key):
        self.round_trips += 1
        return {c.encode() for c in self.user_channels[key]}

    async def expire(self, key, ttl):
        self.round_trips += 1

    async def eval(self, *args):
        # The connect rate limiter (`libs.rate_limit.hit`): first hit, allowed
        self.round_trips += 1
        return 1, 60

    async def delete(self, key):
        self.round_trips += 1
        self.user_keys.pop(key, None)


def redis_manager(client) -> RedisManager:
    manager = RedisManager()
    manager.redis = client
    return manager


def channels(n, prefix="channel"):
    return [f"{prefix}-{i}" for i in range(n)]


def user(user_id):
    return CurrentUser(
        id=user_id, email="someone@example.test", name="someone", exp=4_102_444_800,
        session_id="laptop",
    )


class Socket:
    async def accept(self):
        pass


def gateway(client) -> WebsocketManager:
    manager = WebsocketManager()
    manager.set_grpc_endpoint(ENDPOINT)
    manager.set_redis_manager(redis_manager(client))
    return manager


def hold_users(manager, users_and_channels):
    """Put connected users straight into the manager, as `_register` leaves them."""
    for user_id, channel_ids in users_and_channels.items():
        manager.clients[user_id] = {Socket()}
        for channel_id in channel_ids:
            manager.user_mapping.add_mapping(user_id, channel_id)


def expected_route_commands(users_and_channels):
    """What the pre-pipeline code sent, per user in order: SETEX, then SADDs."""
    commands = []
    for user_id, channel_ids in users_and_channels.items():
        commands.append(
            ("setex", RediKeys.user_grpc_endpoint(user_id), USER_ROUTE_TTL_SECONDS, ENDPOINT)
        )
        for channel_id in channel_ids:
            commands.append(("sadd", RediKeys.channel_grpc_endpoints(channel_id), ENDPOINT))
    return commands


class PipelinedCommands(unittest.IsolatedAsyncioTestCase):
    """RedisManager's pipelined methods against its single-key ones."""

    async def test_add_channels_is_one_round_trip_per_chunk(self):
        client = RecordingRedis()
        ids = channels(ROUTE_PIPELINE_CHUNK * 2 + 7)

        await redis_manager(client).add_grpc_endpoint_to_channels(ids, ENDPOINT)

        self.assertEqual(client.round_trips, 3)
        self.assertEqual(
            client.pipeline_sizes, [ROUTE_PIPELINE_CHUNK, ROUTE_PIPELINE_CHUNK, 7]
        )
        self.assertEqual(client.transactions, [False] * 3)

    async def test_add_and_remove_send_what_the_single_calls_sent(self):
        ids = channels(40)
        single, piped = RecordingRedis(), RecordingRedis()
        for channel_id in ids:
            await redis_manager(single).add_grpc_endpoint_to_channel(channel_id, ENDPOINT)
        for channel_id in ids[:15]:
            await redis_manager(single).remove_grpc_endpoint_from_channel(
                channel_id, ENDPOINT
            )

        await redis_manager(piped).add_grpc_endpoint_to_channels(ids, ENDPOINT)
        await redis_manager(piped).remove_grpc_endpoint_from_channels(ids[:15], ENDPOINT)

        self.assertEqual(piped.commands, single.commands)
        self.assertEqual(piped.sets, single.sets)
        self.assertEqual(single.round_trips, 55)
        self.assertEqual(piped.round_trips, 2)

    async def test_write_routes_sends_what_the_single_calls_sent(self):
        routes = {f"user-{u}": channels(30, prefix=f"u{u}") for u in range(50)}
        single, piped = RecordingRedis(), RecordingRedis()
        for user_id, channel_ids in routes.items():
            await redis_manager(single).set_user_grpc_endpoint(
                user_id, ENDPOINT, USER_ROUTE_TTL_SECONDS
            )
            for channel_id in channel_ids:
                await redis_manager(single).add_grpc_endpoint_to_channel(
                    channel_id, ENDPOINT
                )

        await redis_manager(piped).write_routes(
            list(routes.items()), ENDPOINT, USER_ROUTE_TTL_SECONDS
        )

        self.assertEqual(piped.commands, single.commands)
        self.assertEqual(piped.commands, expected_route_commands(routes))
        self.assertEqual(piped.user_keys, single.user_keys)
        self.assertEqual(single.round_trips, 50 * 31)
        self.assertEqual(piped.round_trips, math.ceil(50 * 31 / ROUTE_PIPELINE_CHUNK))

    async def test_nothing_to_send_is_no_round_trip(self):
        client = RecordingRedis()
        manager = redis_manager(client)

        await manager.add_grpc_endpoint_to_channels([], ENDPOINT)
        await manager.remove_grpc_endpoint_from_channels([], ENDPOINT)
        await manager.write_routes([], ENDPOINT, USER_ROUTE_TTL_SECONDS)

        self.assertEqual(client.round_trips, 0)
        self.assertEqual(client.transactions, [])


class RegisterRoundTrips(unittest.IsolatedAsyncioTestCase):
    @mock.patch.object(settings, "RATE_LIMIT_ENABLED", True)
    async def test_connect_with_many_channels_is_a_few_round_trips(self):
        ids = channels(ROUTE_PIPELINE_CHUNK + 100)
        client = RecordingRedis({RediKeys.user_channels("user-1"): ids})
        manager = gateway(client)

        await manager.add_client(user("user-1"), Socket())

        # EXISTS (has the session ended), the rate limiter's EVAL, SETEX,
        # EXISTS + SMEMBERS (cached membership), then two pipelines for 600 channels
        self.assertEqual(client.round_trips, 7)
        self.assertEqual(client.pipeline_sizes, [ROUTE_PIPELINE_CHUNK, 100])
        self.assertEqual(
            client.user_keys[RediKeys.user_grpc_endpoint("user-1")],
            (USER_ROUTE_TTL_SECONDS, ENDPOINT),
        )
        for channel_id in ids:
            self.assertEqual(client.sets[RediKeys.channel_grpc_endpoints(channel_id)], {ENDPOINT})

    async def test_disconnect_removes_every_route_in_a_few_round_trips(self):
        ids = channels(ROUTE_PIPELINE_CHUNK + 100)
        client = RecordingRedis({RediKeys.user_channels("user-1"): ids})
        manager = gateway(client)
        socket = Socket()
        await manager.add_client(user("user-1"), socket)
        before = client.round_trips

        await manager.remove_client("user-1", socket)

        # Two SREM pipelines, then DELETE of the user key
        self.assertEqual(client.round_trips - before, 3)
        self.assertEqual(client.sets, {})
        self.assertEqual(client.user_keys, {})

    async def test_a_failed_pipeline_still_unroutes_on_teardown(self):
        """Mapping happens before the write, so channels a half-applied
        pipeline did add are removed by the caller's `remove_client`."""
        ids = channels(ROUTE_PIPELINE_CHUNK * 2)
        client = RecordingRedis({RediKeys.user_channels("user-1"): ids})
        client.fail_on_execute = 2
        manager = gateway(client)
        socket = Socket()

        with self.assertRaises(RedisTimeoutError):
            await manager.add_client(user("user-1"), socket)
        self.assertTrue(client.sets, "the fake should have half-applied a chunk")
        await manager.remove_client("user-1", socket)

        self.assertEqual(client.sets, {})
        self.assertEqual(client.user_keys, {})


class ReassertBatches(unittest.IsolatedAsyncioTestCase):
    async def test_round_trips_follow_chunks_not_channels(self):
        users = {f"user-{u}": channels(30, prefix=f"u{u}") for u in range(1000)}
        client = RecordingRedis()
        manager = gateway(client)
        hold_users(manager, users)

        await manager.reassert_routes()

        commands = 1000 * 31
        self.assertLessEqual(client.round_trips, math.ceil(commands / ROUTE_PIPELINE_CHUNK) + 1)
        self.assertGreater(min(client.pipeline_sizes[:-1]), ROUTE_PIPELINE_CHUNK // 2)
        self.assertEqual(client.transactions, [False] * len(client.transactions))

    async def test_keys_and_ttls_are_what_they_were(self):
        users = {f"user-{u}": channels(30, prefix=f"u{u}") for u in range(40)}
        client = RecordingRedis()
        manager = gateway(client)
        hold_users(manager, users)

        await manager.reassert_routes()

        # Channel order within a user comes from a set, so compare per user
        expected = expected_route_commands(users)
        self.assertEqual(sorted(client.commands), sorted(expected))
        self.assertEqual(len(client.commands), len(expected))
        for user_id in users:
            self.assertEqual(
                client.user_keys[RediKeys.user_grpc_endpoint(user_id)],
                (USER_ROUTE_TTL_SECONDS, ENDPOINT),
            )
        # And each user's SETEX still precedes its SADDs
        position = {c: i for i, c in enumerate(client.commands)}
        for user_id, channel_ids in users.items():
            setex = position[expected_route_commands({user_id: []})[0]]
            for channel_id in channel_ids:
                sadd = ("sadd", RediKeys.channel_grpc_endpoints(channel_id), ENDPOINT)
                self.assertLess(setex, position[sadd])

    async def test_a_user_with_more_channels_than_a_chunk(self):
        users = {"big": channels(ROUTE_PIPELINE_CHUNK * 3), "small": channels(2, "s")}
        client = RecordingRedis()
        manager = gateway(client)
        hold_users(manager, users)

        await manager.reassert_routes()

        self.assertEqual(sorted(client.commands), sorted(expected_route_commands(users)))
        self.assertLessEqual(client.round_trips, 5)

    async def test_a_busy_lock_flushes_instead_of_waiting_with_others_held(self):
        users = {f"user-{u}": channels(3, prefix=f"u{u}") for u in range(4)}
        client = RecordingRedis()
        manager = gateway(client)
        hold_users(manager, users)
        busy = manager._lock("user-2")
        await busy.acquire()  # a connect for user-2, stuck in Postgres

        reassert = asyncio.create_task(manager.reassert_routes())
        for _ in range(20):
            await asyncio.sleep(0)

        # The two users before it were written and released
        self.assertIn(RediKeys.user_grpc_endpoint("user-0"), client.user_keys)
        self.assertIn(RediKeys.user_grpc_endpoint("user-1"), client.user_keys)
        self.assertFalse(manager._lock("user-0").locked())
        self.assertFalse(manager._lock("user-1").locked())
        self.assertFalse(reassert.done())

        busy.release()
        await reassert
        self.assertEqual(len(client.user_keys), 4)

    async def test_a_failed_pass_raises_and_leaves_nobody_locked(self):
        users = {f"user-{u}": channels(30, prefix=f"u{u}") for u in range(100)}
        client = RecordingRedis()
        client.fail_on_execute = 2
        manager = gateway(client)
        hold_users(manager, users)

        with self.assertRaises(RedisTimeoutError):
            await manager.reassert_routes()

        self.assertFalse(any(lock.locked() for lock in manager._locks.values()))
        self.assertFalse(manager._reassert_lock.locked())
        # And the next pass writes everything
        await manager.reassert_routes()
        self.assertEqual(len(client.user_keys), 100)

    async def test_a_cancelled_pass_leaves_nobody_locked(self):
        users = {f"user-{u}": channels(30, prefix=f"u{u}") for u in range(100)}
        client = RecordingRedis()
        client.gate = asyncio.Event()  # every pipeline hangs
        manager = gateway(client)
        hold_users(manager, users)

        reassert = asyncio.create_task(manager.reassert_routes())
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertTrue(any(lock.locked() for lock in manager._locks.values()))
        reassert.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reassert

        self.assertFalse(any(lock.locked() for lock in manager._locks.values()))
        self.assertFalse(manager._reassert_lock.locked())

    async def test_a_user_who_left_mid_pass_is_not_written(self):
        users = {f"user-{u}": channels(3, prefix=f"u{u}") for u in range(3)}
        client = RecordingRedis()
        manager = gateway(client)
        hold_users(manager, users)
        busy = manager._lock("user-1")
        await busy.acquire()

        reassert = asyncio.create_task(manager.reassert_routes())
        for _ in range(10):
            await asyncio.sleep(0)
        # user-1's last socket closes while the pass waits for its lock
        del manager.clients["user-1"]
        manager.user_mapping.remove_user_from_channels("user-1")
        busy.release()
        await reassert

        self.assertNotIn(RediKeys.user_grpc_endpoint("user-1"), client.user_keys)
        self.assertEqual(len(client.user_keys), 2)


class SlowReassert:
    """Stands in for the websocket manager: each pass waits on `release`."""

    def __init__(self, failures=0):
        self.release = asyncio.Event()
        self.started = 0
        self.finished = 0
        self.failures = failures
        self.clients = {}

    async def reassert_routes(self):
        self.started += 1
        if self.failures:
            self.failures -= 1
            raise RedisConnectionError("Connection refused")
        await self.release.wait()
        self.finished += 1


class CountingHeartbeat:
    def __init__(self, failures=0):
        self.beats = 0
        self.failures = failures

    async def set_gateway_heartbeat(self, endpoint, ttl):
        if self.failures:
            self.failures -= 1
            raise RedisTimeoutError("Timeout reading from socket")
        self.beats += 1


async def wait_for(condition, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


class Loops(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        patch = mock.patch.object(setup, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_heartbeat_keeps_beating_while_a_reassert_is_slow(self):
        slow = SlowReassert()
        heart = CountingHeartbeat()
        with mock.patch.object(setup, "websocket_manager", slow):
            heartbeat = asyncio.create_task(setup.heartbeat_loop(heart, ENDPOINT))
            reassert = asyncio.create_task(setup.reassert_loop(interval=0.01))
            await wait_for(lambda: slow.started == 1)
            beats_when_stuck = heart.beats

            await wait_for(lambda: heart.beats >= beats_when_stuck + 10)

            self.assertEqual(slow.finished, 0, "the pass is still running")
            await setup.stop_tasks(heartbeat, reassert)
        self.assertTrue(heartbeat.done() and reassert.done())

    async def test_the_heartbeat_does_not_reassert(self):
        slow = SlowReassert()
        heart = CountingHeartbeat()
        with mock.patch.object(setup, "websocket_manager", slow):
            heartbeat = asyncio.create_task(setup.heartbeat_loop(heart, ENDPOINT))
            await wait_for(lambda: heart.beats >= 12)
            await setup.stop_tasks(heartbeat)
        self.assertEqual(slow.started, 0)

    async def test_a_reassert_error_does_not_end_the_loop(self):
        slow = SlowReassert(failures=3)
        slow.release.set()
        with mock.patch.object(setup, "websocket_manager", slow):
            reassert = asyncio.create_task(setup.reassert_loop(interval=0.01))
            await wait_for(lambda: slow.finished >= 2)
            self.assertFalse(reassert.done())
            await setup.stop_tasks(reassert)
        self.assertEqual(slow.started, 5)

    async def test_a_heartbeat_error_does_not_end_the_loop(self):
        heart = CountingHeartbeat(failures=3)
        heartbeat = asyncio.create_task(setup.heartbeat_loop(heart, ENDPOINT))
        await wait_for(lambda: heart.beats >= 2)
        self.assertFalse(heartbeat.done())
        await setup.stop_tasks(heartbeat)

    async def test_stop_tasks_waits_for_a_pass_in_flight(self):
        slow = SlowReassert()
        with mock.patch.object(setup, "websocket_manager", slow):
            reassert = asyncio.create_task(setup.reassert_loop(interval=0.01))
            await wait_for(lambda: slow.started == 1)
            await setup.stop_tasks(reassert)
        self.assertTrue(reassert.cancelled())

    async def test_route_ttl_covers_more_than_two_passes(self):
        """The user key must survive a missed pass (see USER_ROUTE_TTL_SECONDS)."""
        self.assertGreaterEqual(
            USER_ROUTE_TTL_SECONDS, 3 * setup.REASSERT_INTERVAL_SECONDS
        )

if __name__ == "__main__":
    unittest.main()
