"""A reconnecting client sends its cursors and is told what it missed.

The feeds themselves are rest_api's (`libs.db.changes`), and `ws_probe.py`
compares the two against a real Postgres. Here: what a client may ask for, how
big an answer may get, and what it gets when there is none.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import contextlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from libs.db.changes import ChangeFeed
from src.api import routes as router
from src.core.config import settings
from src.websocket import resume
from src.websocket.manager import websocket_manager
from test_routing_race import CHANNELS, FakeBus, FakeRedis
from test_socket_lifecycle import (
    USER,
    ScriptedSocket,
    client_disconnect,
    run,
)


class Database:
    """Channel heads for one member, and the feeds read past them."""

    def __init__(self, heads, size=0):
        self.heads, self.size, self.read = heads, size, []

    async def connection(self, execution_options):
        pass

    async def head_rows(self, db, user_id, channel_ids):
        return {id_: self.heads[id_] for id_ in channel_ids if id_ in self.heads}

    async def changes(self, db, channel_id, after, limit):
        self.read.append((channel_id, after))
        feed = ChangeFeed(changes=[], cursor=self.heads[channel_id], has_more=False)
        return mock.Mock(model_dump_json=lambda: feed.model_dump_json() + " " * self.size)

    def installed(self):
        @contextlib.asynccontextmanager
        async def session():
            yield self

        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(resume, "AsyncSessionLocal", session))
        stack.enter_context(mock.patch.object(resume, "_heads", self.head_rows))
        stack.enter_context(mock.patch.object(resume, "read_changes", self.changes))
        return stack


async def answer(cursors):
    frame = {"event_type": "resume", "cursors": cursors}
    return json.loads(await resume.resumed_frame(USER, frame))["channels"]


class WhatIsAnswered(unittest.IsolatedAsyncioTestCase):
    async def test_only_channels_that_moved_are_read(self):
        behind, current = str(uuid4()), str(uuid4())
        db = Database({behind: 9, current: 4})
        with db.installed():
            feeds = await answer({behind: 7, current: 4})
        self.assertEqual(db.read, [(behind, 7)])
        self.assertEqual({id_: f["cursor"] for id_, f in feeds.items()}, db.heads)

    async def test_a_cursor_ahead_of_the_channel_is_not_taken_for_current(self):
        channel = str(uuid4())
        db = Database({channel: 3})
        with db.installed():
            await answer({channel: 8})
        self.assertEqual(db.read, [(channel, 8)])

    async def test_a_channel_the_user_is_not_in_is_left_out(self):
        with Database({}).installed():
            self.assertEqual(await answer({str(uuid4()): 0}), {})

    async def test_limit_includes_channel_ids_and_envelope(self):
        heads = {str(uuid4()): 5 for _ in range(10)}
        with Database(heads).installed(), mock.patch.object(resume, "MAX_ANSWER_BYTES", 500):
            frame = await resume.resumed_frame(USER, {"cursors": heads})
            self.assertLessEqual(len(frame.encode()), 500)
            self.assertTrue(json.loads(frame)["channels"])

    async def test_the_answer_is_bounded(self):
        heads = {str(uuid4()): 5 for _ in range(10)}
        with Database(heads, size=resume.MAX_ANSWER_BYTES // 4).installed():
            self.assertEqual(len(await answer(dict.fromkeys(heads, 0))), 3)

    async def test_a_failed_read_answers_with_nothing(self):
        with mock.patch.object(resume, "_read", side_effect=ConnectionError("down")):
            self.assertEqual(await answer({str(uuid4()): 0}), {})


class WhatMayBeAsked(unittest.TestCase):
    def test_anything_but_an_id_and_a_number_is_skipped(self):
        good = str(uuid4())
        cursors = {good: 3, "nope": 1}
        for bad in (True, -1, 1.5, "7", None, 2**63):
            cursors[str(uuid4())] = bad
        self.assertEqual(resume._valid_cursors(cursors), {good: 3})
        for junk in (None, [], "x", 4):
            self.assertEqual(resume._valid_cursors(junk), {})

    def test_the_number_of_channels_is_bounded(self):
        asked = {str(uuid4()): 0 for _ in range(resume.MAX_CHANNELS + 5)}
        self.assertEqual(len(resume._valid_cursors(asked)), resume.MAX_CHANNELS)


class OncePerSocket(unittest.IsolatedAsyncioTestCase):
    async def test_a_second_resume_is_ignored(self):
        websocket_manager.set_bus(FakeBus())
        websocket_manager.set_redis_manager(FakeRedis(CHANNELS))
        self.addCleanup(setattr, websocket_manager, "redis_manager", None)
        asked = mock.AsyncMock(return_value="{}")
        text = json.dumps({"event_type": "resume", "cursors": {}})
        frame = {"type": "websocket.receive", "text": text}
        socket = ScriptedSocket([frame, frame, client_disconnect()])
        with (
            mock.patch.object(router, "resumed_frame", asked),
            mock.patch.object(settings, "RATE_LIMIT_ENABLED", False),
        ):
            await run(socket)
        self.assertEqual(asked.await_count, 1)

    async def test_it_is_not_one_of_the_users_messages(self):
        # Refused as one, it was answered "you are sending messages too quickly",
        # and the composer put back a message that had already been delivered.
        websocket_manager.set_bus(FakeBus())
        websocket_manager.set_redis_manager(FakeRedis(CHANNELS))
        self.addCleanup(setattr, websocket_manager, "redis_manager", None)
        asked = mock.AsyncMock(return_value="{}")
        refuse = mock.AsyncMock(return_value=mock.Mock(allowed=False, retry_after=5))
        texts = [
            json.dumps({"event_type": "resume", "cursors": {}}),
            '"resume" is not JSON on its own here',
            '"resume"' + "[" * 60_000,
        ]
        frames = [{"type": "websocket.receive", "text": text} for text in texts]
        socket = ScriptedSocket([*frames[1:], frames[0], client_disconnect()])
        with (
            mock.patch.object(router, "resumed_frame", asked),
            mock.patch.object(router, "hit", refuse),
            mock.patch.object(settings, "RATE_LIMIT_ENABLED", True),
        ):
            await run(socket)
        self.assertEqual(asked.await_count, 1)
        # Junk that only looks like one is still counted
        self.assertEqual(refuse.await_count, 2)


if __name__ == "__main__":
    unittest.main()
