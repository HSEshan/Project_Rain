"""One event that cannot be encoded skips only itself (hot-path review L1).

Delivery serialises each event once with orjson, outside the per-socket
sends. orjson refuses integers above 64 bits, which the stdlib json it
replaced accepted, and the encode was unguarded: one such event raised before
any send, so every event in that `SendEvents` batch went undelivered and the
batch's side effects were skipped.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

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


class UnencodableEvent(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = make_manager(FakeRedis([CHANNEL]))
        self.dispatcher = EventDispatcher()
        self.dispatcher.set_websocket_manager(self.manager)
        self.tabs = [RecordingSocket(), RecordingSocket()]
        user = CurrentUser(id=USER, email="u@example.test", name="u", exp=2**31)
        for tab in self.tabs:
            await self.manager.add_client(user, tab)

    async def test_skips_only_itself(self):
        before = message("before")
        bad = message("bad", metadata={"n": 2**70})
        after = message("after")

        with mock.patch.object(dispatcher_module, "logger") as logger, \
                mock.patch.object(
                    self.dispatcher, "_apply_side_effects", mock.AsyncMock()
                ) as side_effects:
            await self.dispatcher.send_events_to_clients([before, bad, after])

        for tab in self.tabs:
            self.assertEqual([e["text"] for e in tab.sent], ["before", "after"])
        # Side effects still see the whole batch
        side_effects.assert_awaited_once_with([before, bad, after])
        logger.exception.assert_called_once()
        self.assertEqual(
            logger.exception.call_args.kwargs["event_id"], bad.event_id
        )

    async def test_the_wire_format_is_unchanged(self):
        event = message("héllo", metadata={"n": 2**63 - 1})
        await self.dispatcher.send_events_to_clients([event])

        self.assertEqual(
            self.tabs[0].sent, [json.loads(json.dumps(event.model_dump(mode="json")))]
        )


if __name__ == "__main__":
    unittest.main()
