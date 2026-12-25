"""However a socket's handler ends, the socket is unregistered.

Found in the 2026-11-28 review (M1). Only `WebSocketDisconnect` used to reach
`remove_client`, so a single binary frame (Starlette's `receive_text()` raises
`KeyError` on one) or an exception in `add_client` after `accept()` left a dead
socket in `websocket_manager.clients`. It was never unsubscribed, because the
user's socket set never emptied. Every event for that user then fanned out to every zombie. Nothing capped
how many sockets one user could open, so a signed-in script could grow the one
gateway without bound.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jwt  # noqa: E402
from src.api import router  # noqa: E402
from signed_in import open_as  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.websocket.manager import (  # noqa: E402
    MAX_SOCKETS_PER_USER,
    WS_1013_TRY_AGAIN_LATER,
    websocket_manager,
)
from test_routing_race import CHANNELS, FakeBus, FakeRedis  # noqa: E402

USER = str(uuid4())


async def no_snapshot(user_id, redis):
    """Stands in for `ready_frame`, which needs Postgres; see test_snapshot.py."""
    return {"event_type": "ready", "snapshot": None}


class ScriptedSocket:
    """Plays back a list of ASGI receive messages, then waits to be closed."""

    def __init__(self, messages=()):
        self.messages = list(messages)
        self.closed_with = None
        self.sent = []
        self._closed = asyncio.Event()

    async def accept(self):
        await asyncio.sleep(0)

    async def send_json(self, data):
        self.sent.append(data)

    async def receive(self):
        if self.messages:
            return self.messages.pop(0)
        await self._closed.wait()
        return {"type": "websocket.disconnect", "code": self.closed_with}

    async def close(self, code=1000, reason=None):
        self.closed_with = code
        self._closed.set()


def binary_frame():
    return {"type": "websocket.receive", "bytes": b"\x00\x01"}


def client_disconnect():
    return {"type": "websocket.disconnect", "code": 1000}


class FailingRedis(FakeRedis):
    """Redis that fails while a socket is being registered."""

    async def get_user_channel_ids(self, user_id):
        await self._hop()
        raise ConnectionError("redis went away")


def token(seconds=60):
    payload = {
        "sub": "someone@example.test",
        "name": "someone",
        "id": USER,
        "exp": int(time.time()) + seconds,
        "sid": "laptop",
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


async def run(socket, timeout=2):
    with patch.object(router, "ready_frame", no_snapshot):
        await asyncio.wait_for(open_as(socket, token()), timeout=timeout)


class SocketLifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis(CHANNELS)
        websocket_manager.set_bus(FakeBus())
        websocket_manager.set_redis_manager(self.redis)

    async def asyncTearDown(self):
        websocket_manager.clients.clear()
        websocket_manager.user_mapping = type(websocket_manager.user_mapping)()
        websocket_manager.redis_manager = None
        websocket_manager.max_sockets_per_user = MAX_SOCKETS_PER_USER

    def assert_unrouted(self):
        self.assertNotIn(USER, websocket_manager.clients)
        self.assertNotIn(f"u:{USER}", websocket_manager.bus.topics)
        self.assertEqual(websocket_manager.bus.topics, set())

    async def test_binary_frame_closes_with_1003_and_unregisters(self):
        socket = ScriptedSocket([binary_frame()])
        await run(socket)

        self.assertEqual(socket.closed_with, 1003)
        self.assert_unrouted()

    async def test_client_disconnect_unregisters(self):
        socket = ScriptedSocket([client_disconnect()])
        await run(socket)

        self.assertIsNone(socket.closed_with)
        self.assert_unrouted()

    async def test_junk_text_is_ignored_and_the_socket_stays_open(self):
        # Text that is not a valid event is not grounds to close: that path
        # was already handled, and this checks the new frame check kept it.
        socket = ScriptedSocket(
            [{"type": "websocket.receive", "text": "not json"}, client_disconnect()]
        )
        await run(socket)

        self.assertIsNone(socket.closed_with)
        self.assert_unrouted()

    async def test_frames_are_parsed_without_orjson(self):
        # CVE-2026-111182: orjson.loads shares a process-wide key cache, so a
        # client frame must not go through it. A valid message is still
        # queued; NaN is still junk, ignored without closing the socket.
        channel = str(uuid4())
        message = json.dumps(
            {"event_type": "message", "target_id": channel, "text": "hi"}
        )
        nan = '{"event_type": "message", "target_id": "%s", "text": "x", "n": NaN}'
        queued = []

        async def enqueue(event):
            queued.append(event)

        socket = ScriptedSocket(
            [
                {"type": "websocket.receive", "text": nan % channel},
                {"type": "websocket.receive", "text": message},
                client_disconnect(),
            ]
        )
        with (
            patch("orjson.loads", side_effect=AssertionError("orjson.loads")),
            patch.object(router.event_queue, "enqueue_event", enqueue),
            # The limiter needs real Redis; it is covered by its own tests.
            patch.object(settings, "RATE_LIMIT_ENABLED", False),
        ):
            await run(socket)

        self.assertEqual([(e.target_id, e.text) for e in queued], [(channel, "hi")])
        self.assertIsNone(socket.closed_with)
        self.assert_unrouted()

    async def test_add_client_failure_after_accept_unregisters(self):
        websocket_manager.set_redis_manager(FailingRedis(CHANNELS))
        socket = ScriptedSocket()

        with self.assertRaises(ConnectionError):
            await run(socket)

        self.assertNotIn(USER, websocket_manager.clients)

    async def test_failure_leaves_other_sockets_routed(self):
        held = ScriptedSocket()
        held_task = asyncio.create_task(run(held, timeout=5))
        await asyncio.sleep(0.05)
        self.assertEqual(len(websocket_manager.clients[USER]), 1)

        junk = ScriptedSocket([binary_frame()])
        await run(junk)

        self.assertEqual(websocket_manager.clients[USER], {held})
        self.assertIn(f"u:{USER}", websocket_manager.bus.topics)

        await held.close()
        await held_task
        self.assert_unrouted()

    async def test_socket_cap_refuses_with_1013(self):
        websocket_manager.max_sockets_per_user = 3
        held = [ScriptedSocket() for _ in range(3)]
        tasks = [asyncio.create_task(run(s, timeout=5)) for s in held]
        async with asyncio.timeout(5):
            while len(websocket_manager.clients.get(USER, ())) < 3:
                await asyncio.sleep(0.01)
        self.assertEqual(len(websocket_manager.clients[USER]), 3)

        refused = ScriptedSocket()
        await run(refused)

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertNotIn(refused, websocket_manager.clients[USER])
        self.assertEqual(len(websocket_manager.clients[USER]), 3)
        # Refusing the extra socket must not unroute the ones still held
        self.assertIn(f"u:{USER}", websocket_manager.bus.topics)

        for s in held:
            await s.close()
        await asyncio.gather(*tasks)
        self.assert_unrouted()

    async def test_a_slot_frees_when_a_socket_closes(self):
        websocket_manager.max_sockets_per_user = 1
        first = ScriptedSocket([binary_frame()])
        await run(first)

        second = ScriptedSocket([client_disconnect()])
        await run(second)
        self.assertIsNone(second.closed_with)


if __name__ == "__main__":
    unittest.main()
