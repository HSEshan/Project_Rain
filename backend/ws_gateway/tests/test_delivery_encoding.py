"""One event that cannot be encoded skips only itself (hot-path review L1).

Delivery serialises each event once with orjson, outside the per-socket
sends. orjson refuses integers above 64 bits, which the stdlib json it
replaced accepted, and the encode was unguarded: one such event raised before
any send, so every event in that `SendEvents` batch went undelivered and the
batch's side effects were skipped.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from libs.event.schema import Event, EventType, TargetType  # noqa: E402
from src.auth.models import CurrentUser  # noqa: E402
from src.event import event_dispatcher as dispatcher_module  # noqa: E402
from src.event.event_dispatcher import EventDispatcher  # noqa: E402
from test_routing_race import FakeRedis, make_manager  # noqa: E402
from test_token_expiry import RecordingSocket  # noqa: E402

USER = str(uuid4())
SENDER = str(uuid4())
CHANNEL = str(uuid4())


def message(text, metadata=None):
    return Event(
        event_type=EventType.MESSAGE,
        sender_id=SENDER,
        target_type=TargetType.CHANNEL,
        target_id=CHANNEL,
        text=text,
        metadata=metadata,
    )


class SocketDelivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = make_manager(FakeRedis([CHANNEL]))
        self.dispatcher = EventDispatcher()
        self.dispatcher.set_websocket_manager(self.manager)
        self.fast, self.slow = RecordingSocket(), RecordingSocket()
        user = CurrentUser(id=USER, email="u@example.test", name="u", exp=2**31, session_id="s")
        for tab in (self.fast, self.slow):
            await self.manager.add_client(user, tab)
        self.started, self.release = asyncio.Event(), asyncio.Event()
        send = self.slow.send_text

        async def stall_first(data):
            if not self.started.is_set():
                self.started.set()
                await self.release.wait()
            await send(data)

        self.slow.send_text = stall_first

    async def test_overlapping_batches_and_direct_reply_share_fifo(self):
        deliver = self.dispatcher.send_events_to_clients
        async with asyncio.timeout(1):
            first = asyncio.create_task(deliver([message("1"), message("2")]))
            await self.started.wait()
            self.manager.enqueue_frame(self.slow, {"text": "reply"})
            await deliver([message("3")])
            await first
            self.assertEqual([e["text"] for e in self.fast.sent], ["1", "2", "3"])
            self.assertEqual(self.slow.sent, [])
            self.release.set()
            await asyncio.sleep(0)
            self.assertEqual(
                [e["text"] for e in self.slow.sent], ["1", "2", "reply", "3"]
            )

    async def test_timeout_and_stalled_close_do_not_block_delivery(self):
        closed = asyncio.Event()

        async def close(code, reason=None):
            self.slow.closed_with = code
            try:
                await self.release.wait()
            finally:
                closed.set()

        self.slow.close = close
        with mock.patch("src.websocket.manager.FRAME_TIMEOUT_SECONDS", 0.05):
            async with asyncio.timeout(1):
                await self.dispatcher.send_events_to_clients([message("first")])
                self.assertIsNone(self.slow.closed_with)
                await closed.wait()
                self.assertEqual(self.slow.closed_with, 1013)
                self.assertFalse(self.manager.enqueue_frame(self.slow, "late"))
                # Not a failure again for every later event
                self.assertTrue(await self.dispatcher.send_events_to_clients([message("next")]))

    async def test_large_batch_drains_fast_tab_while_slow_tab_overflows(self):
        from src.websocket.manager import MAX_PENDING_FRAMES

        texts = [str(n) for n in range(MAX_PENDING_FRAMES + 1)]
        async with asyncio.timeout(1):
            accepted = await self.dispatcher.send_events_to_clients(
                [message(text) for text in texts]
            )
            await self.slow._closed.wait()
        self.assertFalse(accepted)
        self.assertEqual(self.slow.closed_with, 1013)
        self.assertEqual([e["text"] for e in self.fast.sent], texts)

    async def test_overflow_rejects_and_closes_only_the_stalled_tab(self):
        from libs.event.codec import EventCodec
        from src.grpc import grpc_server

        deliver = self.dispatcher.send_events_to_clients
        with (
            mock.patch("src.websocket.manager.MAX_PENDING_FRAMES", 2),
            mock.patch.object(grpc_server, "event_dispatcher", self.dispatcher),
        ):
            async with asyncio.timeout(1):
                await deliver([message("1"), message("2")])
                ack = await grpc_server.EventService().SendEvent(
                    EventCodec.to_grpc(message("3")), None
                )
                self.assertFalse(ack.success)
                await self.slow._closed.wait()
        self.assertEqual(self.slow.closed_with, 1013)
        self.assertEqual([e["text"] for e in self.fast.sent], ["1", "2", "3"])


class UnencodableEvent(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = make_manager(FakeRedis([CHANNEL]))
        self.dispatcher = EventDispatcher()
        self.dispatcher.set_websocket_manager(self.manager)
        self.tabs = [RecordingSocket(), RecordingSocket()]
        user = CurrentUser(id=USER, email="u@example.test", name="u", exp=2**31, session_id="s")
        for tab in self.tabs:
            await self.manager.add_client(user, tab)

    async def test_skips_only_itself(self):
        before = message("before")
        bad = message("bad", metadata={"n": 2**70, "channels_changed": True})
        after = message("after")

        with (
            mock.patch.object(dispatcher_module, "logger") as logger,
            mock.patch.object(self.manager, "refresh_user_channels") as refresh,
        ):
            await self.dispatcher.send_events_to_clients([before, bad, after])
        refresh.assert_awaited_once_with(CHANNEL)

        for tab in self.tabs:
            self.assertEqual([e["text"] for e in tab.sent], ["before", "after"])
        logger.exception.assert_called_once()
        self.assertEqual(
            logger.exception.call_args.kwargs["event_id"], bad.event_id
        )

    async def test_bad_metadata_does_not_abort_grpc_batch(self):
        from libs.event.codec import EventCodec
        from libs.event.event_pb2 import EventBatch
        from src.grpc import grpc_server

        events = [EventCodec.to_grpc(message(t)) for t in ("first", "bad", "last")]
        events[1].metadata = "{"
        with mock.patch.object(grpc_server, "event_dispatcher", self.dispatcher):
            await grpc_server.EventService().SendEvents(EventBatch(events=events), None)
        self.assertEqual([e["text"] for e in self.tabs[0].sent], ["first", "last"])

    def change(self, user):
        return Event(
            event_type=EventType.NOTIFICATION,
            sender_id=SENDER,
            target_type=TargetType.USER,
            target_id=user,
            text="change",
            metadata={"channels_changed": True},
        )

    async def test_refresh_only_changes_later_recipients(self):
        self.manager.user_mapping.remove_mapping(USER, CHANNEL)
        with mock.patch.object(
            self.manager, "refresh_user_channels", wraps=self.manager.refresh_user_channels
        ) as refresh:
            await self.dispatcher.send_events_to_clients(
                [message("before"), self.change(USER), self.change(USER), message("after")]
            )
        refresh.assert_awaited_once_with(USER)
        self.assertEqual(
            [e["text"] for e in self.tabs[0].sent], ["change", "change", "after"]
        )

    async def test_failed_refresh_does_not_block_other_users(self):
        with mock.patch.object(
            self.manager, "refresh_user_channels", side_effect=[ConnectionError(), None]
        ) as refresh:
            await self.dispatcher.send_events_to_clients(
                [message("first"), self.change(SENDER), self.change(USER), message("last")]
            )
        self.assertEqual(refresh.await_args_list, [mock.call(SENDER), mock.call(USER)])
        self.assertEqual(
            [e["text"] for e in self.tabs[0].sent], ["first", "change", "last"]
        )

    async def test_the_wire_format_is_unchanged(self):
        event = message("héllo", metadata={"n": 2**63 - 1})
        await self.dispatcher.send_events_to_clients([event])

        self.assertEqual(
            self.tabs[0].sent, [json.loads(json.dumps(event.model_dump(mode="json")))]
        )


class TheActorsOwnChange(unittest.IsolatedAsyncioTestCase):
    """A change reaches every tab of the person who made it (numbering review L5).

    The editing tab applies the REST response at once, but its cursor moves on
    this event, and the actor's other tabs see the edit only through it. A
    sender filter here would cost every edit a `/changes` request.
    """

    async def test_an_edit_reaches_all_of_the_actors_tabs(self):
        manager = make_manager(FakeRedis([CHANNEL]))
        dispatcher = EventDispatcher()
        dispatcher.set_websocket_manager(manager)
        tabs = [RecordingSocket(), RecordingSocket()]
        user = CurrentUser(id=USER, email="u@example.test", name="u", exp=2**31, session_id="s")
        for tab in tabs:
            await manager.add_client(user, tab)

        edit = Event(
            event_type=EventType.MESSAGE_UPDATE,
            sender_id=USER,
            target_type=TargetType.CHANNEL,
            target_id=CHANNEL,
            text="edited",
            metadata={"action": "message_edited", "change_seq": 5},
        )
        await dispatcher.send_events_to_clients([edit])

        for tab in tabs:
            self.assertEqual([e["event_id"] for e in tab.sent], [edit.event_id])


if __name__ == "__main__":
    unittest.main()
