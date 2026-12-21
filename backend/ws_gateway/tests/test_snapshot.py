"""`READY` is the first frame on a socket, and nothing delivered meanwhile is lost.

A snapshot takes a moment to read. An event sent ahead of it would be applied and
then overwritten by the older snapshot, so a message could arrive and its unread
mark disappear. Events for a new socket therefore wait until `READY` has gone.

What the snapshot contains is checked against rest_api's answers in
`backend/tests/e2e/ws_probe.py`, which has a Postgres.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.api import router  # noqa: E402
from src.api.router import websocket_endpoint  # noqa: E402
from src.database import bounded  # noqa: E402
from src.websocket import snapshot  # noqa: E402
from src.websocket.manager import MAX_PENDING_FRAMES, websocket_manager  # noqa: E402
from test_routing_race import CHANNELS, ENDPOINT, FakeRedis  # noqa: E402
from test_socket_lifecycle import USER, ScriptedSocket, token  # noqa: E402

READY = {"event_type": "ready", "snapshot": {"channels": []}}


class TextSocket(ScriptedSocket):
    async def send_text(self, data):
        self.sent.append(json.loads(data))


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.001)


class ReadyComesFirst(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.reading = asyncio.Event()
        self.finish = asyncio.Event()

        async def slow_snapshot(user_id, redis):
            self.reading.set()
            await self.finish.wait()
            return READY

        patcher = mock.patch.object(router, "ready_frame", slow_snapshot)
        patcher.start()
        self.addCleanup(patcher.stop)
        websocket_manager.set_grpc_endpoint(ENDPOINT)
        websocket_manager.set_redis_manager(FakeRedis(CHANNELS))
        self.socket = TextSocket()
        self.task = asyncio.create_task(websocket_endpoint(self.socket, token()))
        await asyncio.wait_for(self.reading.wait(), 2)

    async def asyncTearDown(self):
        self.finish.set()
        await self.socket.close()
        await asyncio.wait_for(self.task, 2)
        websocket_manager.user_mapping = type(websocket_manager.user_mapping)()
        websocket_manager.redis_manager = None

    def deliver(self, n):
        return websocket_manager.enqueue_frame(self.socket, json.dumps({"n": n}))

    async def test_events_during_the_snapshot_follow_it_in_order(self):
        # Registered already: an event now has somewhere to go
        self.assertIn(self.socket, websocket_manager.clients[USER])
        self.assertTrue(self.deliver(1))
        self.assertTrue(self.deliver(2))
        await asyncio.sleep(0.01)
        self.assertEqual(self.socket.sent, [])

        self.finish.set()
        await until(lambda: len(self.socket.sent) == 3)
        self.deliver(3)
        await until(lambda: len(self.socket.sent) == 4)
        self.assertEqual(self.socket.sent, [READY, {"n": 1}, {"n": 2}, {"n": 3}])

    async def test_waiting_for_the_snapshot_does_not_count_as_a_slow_client(self):
        with mock.patch("src.websocket.manager.FRAME_TIMEOUT_SECONDS", 0.05):
            self.deliver(1)
            await asyncio.sleep(0.1)
            self.finish.set()
            await until(lambda: len(self.socket.sent) == 2)
        self.assertIsNone(self.socket.closed_with)

    async def test_the_hold_is_bounded(self):
        for n in range(MAX_PENDING_FRAMES):
            self.assertTrue(self.deliver(n))
        self.assertFalse(self.deliver(-1))
        await until(lambda: self.socket.closed_with == 1013)


class AFailedSnapshotIsStillReady(unittest.IsolatedAsyncioTestCase):
    """The client is told at once, so it can ask rest_api instead."""

    EMPTY = {"event_type": "ready", "snapshot": None}

    async def test_an_error(self):
        with mock.patch.object(snapshot, "_read", side_effect=ConnectionError("down")):
            self.assertEqual(await snapshot.ready_frame(USER, None), self.EMPTY)

    async def test_a_database_that_hangs(self):
        async def hang(user_id, redis):
            await asyncio.Event().wait()

        with (
            mock.patch.object(snapshot, "_read", hang),
            mock.patch.object(bounded, "READ_TIMEOUT_SECONDS", 0.01),
        ):
            self.assertEqual(await snapshot.ready_frame(USER, None), self.EMPTY)

    async def test_a_connection_that_hangs_while_closing(self):
        # Seen with Postgres paused mid-query: the cancelled read went on to
        # wait for the dead connection to close, and the socket with it.
        closed = asyncio.Event()

        async def hang(user_id, redis):
            try:
                await asyncio.Event().wait()
            finally:
                await closed.wait()

        with (
            mock.patch.object(snapshot, "_read", hang),
            mock.patch.object(bounded, "READ_TIMEOUT_SECONDS", 0.01),
        ):
            frame = asyncio.create_task(snapshot.ready_frame(USER, None))
            done, _ = await asyncio.wait({frame}, timeout=0.5)
            closed.set()
            self.assertTrue(done, "still waiting for the connection to close")
            self.assertEqual(await frame, self.EMPTY)


if __name__ == "__main__":
    unittest.main()
