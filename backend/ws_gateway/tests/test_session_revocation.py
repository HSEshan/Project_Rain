"""When a session ends, its sockets close at once, and only its own.

A user is often signed in twice, and the demo is one account shared by every
visitor, so closing by user would disconnect people who did nothing.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jwt  # noqa: E402
from libs.event.schema import Event, EventAction, EventType, TargetType  # noqa: E402
from src.api import router  # noqa: E402
from src.api.router import websocket_endpoint  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.event.event_dispatcher import EventDispatcher  # noqa: E402
from src.websocket.manager import websocket_manager  # noqa: E402
from test_routing_race import CHANNELS, ENDPOINT, FakeRedis  # noqa: E402
from test_socket_lifecycle import USER, no_snapshot  # noqa: E402
from test_token_expiry import RecordingSocket  # noqa: E402


class RevocationList:
    def __init__(self):
        self.revoked = set()

    async def exists(self, key):
        return int(key in self.revoked)

    async def mget(self, keys):
        return [b"1" if key in self.revoked else None for key in keys]


class StubbornSocket(RecordingSocket):
    """A client that does not answer the close, and keeps sending."""

    def __init__(self):
        super().__init__()
        self.closes = 0
        self.incoming = asyncio.Queue()

    async def receive(self):
        return await self.incoming.get()

    async def close(self, code=1000, reason=None):
        self.closes += 1
        await super().close(code, reason)

    def hang_up(self):
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": 1006})


def token(session_id):
    payload = {
        "sub": "someone@example.test",
        "name": "someone",
        "id": USER,
        "exp": int(time.time()) + 60,
    }
    if session_id:
        payload["sid"] = session_id
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def ended(session_id):
    return Event(
        event_type=EventType.NOTIFICATION,
        sender_id=USER,
        target_type=TargetType.USER,
        target_id=USER,
        text="",
        metadata={
            "action": EventAction.SESSION_REVOKED.value,
            "session_id": session_id,
        },
    )


class SessionRevocation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.routes = FakeRedis(CHANNELS)
        self.routes.redis = self.list = RevocationList()
        websocket_manager.set_grpc_endpoint(ENDPOINT)
        websocket_manager.set_redis_manager(self.routes)
        self.dispatcher = EventDispatcher()
        self.dispatcher.set_websocket_manager(websocket_manager)
        patcher = mock.patch.object(router, "ready_frame", no_snapshot)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The fake Redis has no `eval`; CI leaves the limit on, compose turns it off
        limit = mock.patch.object(settings, "RATE_LIMIT_ENABLED", False)
        limit.start()
        self.addCleanup(limit.stop)
        self.open = []

    async def asyncTearDown(self):
        for socket, task in self.open:
            await socket.close()
            if isinstance(socket, StubbornSocket):
                socket.hang_up()
            await asyncio.wait_for(task, 2)
        self.assertEqual(websocket_manager._sessions, {})
        websocket_manager.redis_manager = None

    async def connect(self, session_id, socket=None):
        """A socket, once the gateway has sent `READY` or closed it."""
        socket = socket or RecordingSocket()
        task = asyncio.create_task(websocket_endpoint(socket, token(session_id)))
        self.open.append((socket, task))
        async with asyncio.timeout(2):
            while not socket.sent and socket.closed_with is None:
                await asyncio.sleep(0.001)
        return socket

    async def test_only_the_ended_sessions_sockets_close(self):
        laptop, laptop_tab = await self.connect("laptop"), await self.connect("laptop")
        phone, older = await self.connect("phone"), await self.connect(None)

        await self.dispatcher.send_events_to_clients([ended("laptop")])
        async with asyncio.timeout(2):
            while not (laptop.closed_with and laptop_tab.closed_with):
                await asyncio.sleep(0.001)

        # 1008, so the client renews, is refused, and shows the sign-in page
        self.assertEqual((laptop.closed_with, laptop_tab.closed_with), (1008, 1008))
        self.assertIsNone(phone.closed_with)
        self.assertIsNone(older.closed_with)
        # The notice is for the gateway
        self.assertEqual(len(phone.sent), 1)

    async def test_a_notice_without_a_session_closes_nothing(self):
        older = await self.connect(None)
        await self.dispatcher.send_events_to_clients([ended(None)])
        await asyncio.sleep(0.01)
        self.assertIsNone(older.closed_with)

    async def test_an_ended_sessions_token_opens_no_socket(self):
        self.list.revoked.add("revoked_session:laptop")
        refused = await self.connect("laptop")
        self.assertEqual((refused.closed_with, refused.sent), (1008, []))
        self.assertIsNone((await self.connect("phone")).closed_with)

    async def test_a_session_that_ends_while_its_socket_is_registering(self):
        # The notice finds no socket yet, so the list has to be read after
        register = websocket_manager._register

        async def end_during_register(*args):
            await self.dispatcher.send_events_to_clients([ended("laptop")])
            self.list.revoked.add("revoked_session:laptop")
            await register(*args)

        with mock.patch.object(websocket_manager, "_register", end_during_register):
            refused = await self.connect("laptop")
        self.assertEqual((refused.closed_with, refused.sent), (1008, []))

    async def test_a_lost_notice_is_made_up_for_by_the_recheck(self):
        laptop, phone = await self.connect("laptop"), await self.connect("phone")
        self.list.revoked.add("revoked_session:laptop")  # and no event arrives

        await websocket_manager.recheck_sessions()
        await asyncio.sleep(0.01)

        self.assertEqual(laptop.closed_with, 1008)
        self.assertIsNone(phone.closed_with)

    async def send_message(self, socket):
        """The mock that would have been handed the message, once it is read."""
        with mock.patch.object(router.event_queue, "enqueue_event") as accepted:
            frame = {"event_type": "message", "receiver_id": USER, "text": "hi"}
            socket.incoming.put_nowait(
                {"type": "websocket.receive", "text": json.dumps(frame)}
            )
            async with asyncio.timeout(2):
                while socket.incoming.qsize():
                    await asyncio.sleep(0.001)
            await asyncio.sleep(0.01)
        return accepted

    async def test_nothing_sent_after_the_session_ended_is_accepted(self):
        laptop = await self.connect("laptop", StubbornSocket())
        await self.dispatcher.send_events_to_clients([ended("laptop")])
        (await self.send_message(laptop)).assert_not_called()

    async def test_a_slow_clients_message_still_counts_while_it_is_closed(self):
        # Closed for reading too slowly, not for its session: the composer has
        # already cleared what it sent
        laptop = await self.connect("laptop", StubbornSocket())
        websocket_manager._writers[laptop].close(1013)
        (await self.send_message(laptop)).assert_called_once()

        # Until the session ends as well
        await self.dispatcher.send_events_to_clients([ended("laptop")])
        (await self.send_message(laptop)).assert_not_called()

    async def test_a_notice_that_arrives_during_the_list_check_closes_once(self):
        calls = 0

        async def exists(key):
            # The first check is made before registering, the second after
            nonlocal calls
            calls += 1
            if not websocket_manager.clients.get(USER):
                return 0
            await self.dispatcher.send_events_to_clients([ended("laptop")])
            await asyncio.sleep(0.01)
            return 1

        self.list.exists = exists
        laptop = StubbornSocket()
        await self.connect("laptop", laptop)
        laptop.hang_up()
        await asyncio.sleep(0.01)
        self.assertEqual((laptop.closed_with, laptop.closes), (1008, 1))

    async def test_an_ended_session_does_not_use_up_the_users_connects(self):
        self.list.revoked.add("revoked_session:laptop")
        with mock.patch.object(websocket_manager, "_connect_allowed") as counted:
            refused = await self.connect("laptop")
        self.assertEqual(refused.closed_with, 1008)
        counted.assert_not_called()


if __name__ == "__main__":
    unittest.main()
