"""A user may only open so many sockets per minute.

Found in the 2026-11-28 review (M1): nothing limited how often one signed-in
user could connect, and every connect walks the user's channels in Redis and
Postgres. Over `CONNECT_RATE` the socket is closed with 1013, not 1008: the
client answers 1008 by renewing its token and reconnecting at once, which would
turn the limit into a reconnect loop. If Redis is unavailable the connect is
allowed, as every `libs.rate_limit` rule does.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from libs.demo import DEMO_EMAIL  # noqa: E402
from redis.exceptions import ConnectionError as RedisConnectionError  # noqa: E402
from src.auth.models import CurrentUser  # noqa: E402
from src.websocket import manager as manager_module  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.websocket.manager import (  # noqa: E402
    CONNECT_RATE,
    MAX_SOCKETS_PER_USER,
    WS_1013_TRY_AGAIN_LATER,
    websocket_manager,
)
from test_routing_race import CHANNELS, ENDPOINT, FakeRedis  # noqa: E402
from test_socket_lifecycle import USER, ScriptedSocket, client_disconnect, run  # noqa: E402


class CountingRedis:
    """Enough of redis.asyncio.Redis for `libs.rate_limit.hit`: one counter per
    key, never expiring within a test."""

    def __init__(self):
        self.counts: dict[str, int] = {}

    async def eval(self, script, numkeys, key, window):
        await asyncio.sleep(0)
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], window]

    async def exists(self, key):
        return 0  # no session has ended


class BrokenRedis:
    async def eval(self, *args):
        raise RedisConnectionError("redis went away")

    exists = eval


class RoutingWithLimiter(FakeRedis):
    """The routing fake, plus the raw client the limiter reads."""

    def __init__(self, channels, redis):
        super().__init__(channels)
        self.redis = redis


class ConnectRateLimit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enabled = settings.RATE_LIMIT_ENABLED
        settings.RATE_LIMIT_ENABLED = True
        # The socket cap is not under test: keep it out of the way
        websocket_manager.max_sockets_per_user = CONNECT_RATE.limit * 2
        websocket_manager.set_grpc_endpoint(ENDPOINT)

    async def asyncTearDown(self):
        settings.RATE_LIMIT_ENABLED = self.enabled
        websocket_manager.clients.clear()
        websocket_manager.user_mapping = type(websocket_manager.user_mapping)()
        websocket_manager.redis_manager = None
        websocket_manager.max_sockets_per_user = MAX_SOCKETS_PER_USER

    async def connect_and_leave(self):
        socket = ScriptedSocket([client_disconnect()])
        await run(socket)
        return socket

    async def test_over_the_limit_closes_with_1013(self):
        routing = RoutingWithLimiter(CHANNELS, CountingRedis())
        websocket_manager.set_redis_manager(routing)

        for _ in range(CONNECT_RATE.limit):
            socket = await self.connect_and_leave()
            self.assertIsNone(socket.closed_with)

        refused = await self.connect_and_leave()

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertNotIn(USER, websocket_manager.clients)
        self.assertNotIn(USER, routing.user_endpoints)

    async def test_refusal_is_logged_once_per_window(self):
        # 2026-11-30 review (R-L2): every refused attempt logged a warning, and
        # a client stuck in a reconnect loop made that ~100 lines a minute.
        websocket_manager.set_redis_manager(
            RoutingWithLimiter(CHANNELS, CountingRedis())
        )

        with mock.patch.object(manager_module, "logger") as logger:
            for _ in range(CONNECT_RATE.limit):
                await self.connect_and_leave()
            refusals = [await self.connect_and_leave() for _ in range(5)]

        for refused in refusals:
            self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        warned = [
            call
            for call in logger.warning.call_args_list
            if call.args and "Connect rate limit" in call.args[0]
        ]
        self.assertEqual(len(warned), 1)
        self.assertGreater(warned[0].kwargs["retry_after"], 0)

    async def test_refusal_does_not_unroute_a_held_socket(self):
        limiter = CountingRedis()
        routing = RoutingWithLimiter(CHANNELS, limiter)
        websocket_manager.set_redis_manager(routing)

        held = ScriptedSocket()
        held_task = asyncio.create_task(run(held, timeout=5))
        await asyncio.sleep(0.05)
        # Spend the rest of the window
        for key in limiter.counts:
            limiter.counts[key] = CONNECT_RATE.limit

        refused = await self.connect_and_leave()

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertEqual(websocket_manager.clients[USER], {held})
        self.assertEqual(routing.user_endpoints.get(USER), ENDPOINT)

        await held.close()
        await held_task

    async def test_redis_error_fails_open(self):
        websocket_manager.set_redis_manager(RoutingWithLimiter(CHANNELS, BrokenRedis()))

        for _ in range(CONNECT_RATE.limit + 5):
            socket = await self.connect_and_leave()
            self.assertIsNone(socket.closed_with)

    async def test_no_redis_client_fails_open(self):
        websocket_manager.set_redis_manager(RoutingWithLimiter(CHANNELS, None))

        for _ in range(CONNECT_RATE.limit + 5):
            socket = await self.connect_and_leave()
            self.assertIsNone(socket.closed_with)

    async def test_demo_visitors_are_counted_apart(self):
        # They share one account. One visitor's script must not lock out the rest.
        def visitor(session):
            return CurrentUser(
                id=USER, email=DEMO_EMAIL, name="demo", exp=4_102_444_800,
                session_id=session,
            )

        websocket_manager.max_sockets_per_user = 2
        websocket_manager.set_redis_manager(
            RoutingWithLimiter(CHANNELS, CountingRedis())
        )

        opened = []

        async def admitted(session):
            socket = ScriptedSocket([])
            opened.append(socket)
            return await websocket_manager.add_client(visitor(session), socket)

        first = [await admitted("visit-1") for _ in range(3)]
        self.assertEqual(first, [True, True, False])
        self.assertTrue(await admitted("visit-2"))
        for socket in opened:
            await websocket_manager.remove_client(USER, socket)

        for _ in range(CONNECT_RATE.limit):
            allowed = await websocket_manager._connect_allowed(
                visitor("visit-1").limit_key
            )
        self.assertFalse(allowed)
        self.assertTrue(
            await websocket_manager._connect_allowed(visitor("visit-2").limit_key)
        )

    async def test_disabled_does_not_count(self):
        settings.RATE_LIMIT_ENABLED = False
        limiter = CountingRedis()
        websocket_manager.set_redis_manager(RoutingWithLimiter(CHANNELS, limiter))

        for _ in range(CONNECT_RATE.limit + 5):
            socket = await self.connect_and_leave()
            self.assertIsNone(socket.closed_with)
        self.assertEqual(limiter.counts, {})


if __name__ == "__main__":
    unittest.main()
