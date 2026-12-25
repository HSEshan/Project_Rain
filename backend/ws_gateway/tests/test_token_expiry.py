"""A socket must not outlive its access token.

The endpoint closes it with 1008 at the token's `exp`, which the client answers
by renewing and reconnecting.

Real time, not a fake clock: tokens here expire a second or two out, so the
module takes a few seconds.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jwt  # noqa: E402
from src.api import router  # noqa: E402
from signed_in import open_as  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.websocket.manager import websocket_manager  # noqa: E402
from test_routing_race import FakeBus, FakeRedis  # noqa: E402
from test_socket_lifecycle import no_snapshot  # noqa: E402

# Real ids: Event validates them, unlike the routing-race fakes
USER = str(uuid4())
CHANNELS = [str(uuid4()) for _ in range(4)]


class RecordingSocket:
    def __init__(self):
        self.sent = []
        self.closed_with = None
        self._closed = asyncio.Event()

    async def accept(self):
        await asyncio.sleep(0)

    async def send_json(self, data):
        self.sent.append(data)

    async def send_text(self, data):
        # Delivery serialises once per event and sends text
        self.sent.append(json.loads(data))

    async def receive(self):
        # A tab left open: the client never sends anything
        await self._closed.wait()
        return {"type": "websocket.disconnect", "code": self.closed_with}

    async def close(self, code=1000, reason=None):
        self.closed_with = code
        self._closed.set()


# One event-loop clock tick (~16 ms on Windows) with room to spare, and still
# far short of the two seconds a socket that ignored `exp` would be early by.
EARLY_WAKE_SLACK = 0.1


class SocketClosesAtTokenExpiry(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        websocket_manager.set_redis_manager(FakeRedis(CHANNELS))
        websocket_manager.set_bus(FakeBus())

    async def asyncTearDown(self):
        websocket_manager.clients.clear()
        websocket_manager.redis_manager = None

    def token(self, exp):
        payload = {"sub": "someone@example.test", "name": "someone", "id": USER}
        payload |= {"exp": exp, "sid": "laptop"}
        return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

    async def test_idle_socket_is_closed_with_1008_and_unsubscribed(self):
        exp = int(time.time()) + 2
        socket = RecordingSocket()

        try:
            with mock.patch.object(router, "ready_frame", no_snapshot):
                await asyncio.wait_for(
                    open_as(socket, self.token(exp)),
                    timeout=exp - time.time() + 2,
                )
        except TimeoutError:
            self.fail("socket was still open two seconds after its token expired")

        self.assertEqual(socket.closed_with, 1008)
        # At `exp`, not seconds before it. Not `>= exp` exactly: asyncio fires
        # a timer up to one clock tick early by design (`_run_once` runs
        # anything due within `_clock_resolution`), and that tick is ~16 ms on
        # Windows, so the close landed a few ms before `exp` about one run in
        # three. Early is the safe side of "a socket may not outlive its
        # token", so the gateway is left as it is and the test allows a tick.
        self.assertGreaterEqual(time.time(), exp - EARLY_WAKE_SLACK)
        self.assertNotIn(USER, websocket_manager.clients)
        self.assertEqual(websocket_manager.bus.topics, set())



class IncompleteTokenIsRefused(unittest.IsolatedAsyncioTestCase):
    """Without `exp` a token never expires; without `sid` signing out cannot end it."""

    async def test_signed_token_without_exp_or_sid_is_1008(self):
        from fastapi import WebSocketException

        from src.auth.service import get_current_user_ws

        whole = {
            "sub": "someone@example.test",
            "name": "someone",
            "id": USER,
            "exp": int(time.time()) + 60,
            "sid": "laptop",
        }
        for missing in ("exp", "sid"):
            payload = {key: value for key, value in whole.items() if key != missing}
            token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
            with self.subTest(missing), self.assertRaises(WebSocketException) as caught:
                await get_current_user_ws(token)
            self.assertEqual(caught.exception.code, 1008)

if __name__ == "__main__":
    unittest.main()
