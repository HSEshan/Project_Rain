"""When everyone reconnects at once, they are let in a few at a time, in order.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import status  # noqa: E402
from src.api import router  # noqa: E402
from src.websocket.manager import websocket_manager  # noqa: E402
from signed_in import open_as  # noqa: E402
from test_routing_race import CHANNELS, FakeBus, FakeRedis  # noqa: E402
from test_socket_lifecycle import ScriptedSocket, token  # noqa: E402

READY = {"event_type": "ready", "snapshot": None}


class Browser(ScriptedSocket):
    accepted = False

    async def accept(self):
        self.accepted = True


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


class ConnectQueue(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # One snapshot finishes per `release` of this
        self.finish = asyncio.Semaphore(0)

        async def snapshot(user_id, redis):
            await self.finish.acquire()
            return READY

        for patcher in (
            mock.patch.object(router, "ready_frame", snapshot),
            mock.patch.object(router, "_turns", asyncio.Semaphore(router.MAX_CONNECTING)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        websocket_manager.set_bus(FakeBus())
        websocket_manager.set_redis_manager(FakeRedis(CHANNELS))
        self.browsers: list[Browser] = []
        self.tasks: list[asyncio.Task] = []

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        websocket_manager.user_mapping = type(websocket_manager.user_mapping)()
        websocket_manager.redis_manager = None

    async def connect(self, count: int):
        for _ in range(count):
            browser = Browser()
            self.browsers.append(browser)
            self.tasks.append(asyncio.create_task(open_as(browser, token())))
        await settle()

    def accepted(self) -> list[bool]:
        return [browser.accepted for browser in self.browsers]

    async def test_the_rest_wait_unaccepted_and_get_in_first_come_first_served(self):
        n = router.MAX_CONNECTING
        await self.connect(n + 2)
        self.assertEqual(self.accepted(), [True] * n + [False, False])

        self.finish.release()
        await settle()
        self.assertEqual(self.accepted(), [True] * (n + 1) + [False])
        # Being let in is what takes a turn, not staying
        self.assertEqual(sum(b.sent == [READY] for b in self.browsers), 1)
        self.assertEqual([b.closed_with for b in self.browsers], [None] * (n + 2))

    async def test_a_failed_connect_gives_its_turn_back(self):
        with mock.patch.object(
            websocket_manager, "add_client", side_effect=ConnectionError("redis went away")
        ):
            await self.connect(router.MAX_CONNECTING)
        self.assertTrue(all(isinstance(t.exception(), ConnectionError) for t in self.tasks))

        await self.connect(1)
        self.assertTrue(self.browsers[-1].accepted)

    async def test_waiting_too_long_is_refused_without_being_let_in(self):
        await self.connect(router.MAX_CONNECTING)
        with mock.patch.object(router, "MAX_WAIT_IN_LINE_SECONDS", 0.01):
            await self.connect(1)
            await asyncio.wait_for(self.tasks[-1], 1)
        late = self.browsers[-1]
        self.assertFalse(late.accepted)
        self.assertEqual(late.closed_with, status.WS_1013_TRY_AGAIN_LATER)

        # And it did not take a turn with it
        self.finish.release()
        await self.connect(1)
        self.assertTrue(self.browsers[-1].accepted)

    async def test_a_stuck_connect_does_not_hold_up_the_line_for_ever(self):
        n = router.MAX_CONNECTING
        # Longer than a slow machine takes to open them all (90 ms seen)
        with mock.patch.object(router, "MAX_TURN_SECONDS", 0.5):
            await self.connect(n + 1)
            self.assertFalse(self.browsers[-1].accepted)
            async with asyncio.timeout(5):
                while not self.browsers[-1].accepted:
                    await asyncio.sleep(0.01)

        # The stuck ones finishing late do not give their turns back again
        for _ in range(n + 1):
            self.finish.release()
        await settle()
        await self.connect(n + 1)
        self.assertEqual(self.accepted()[-2:], [True, False])


if __name__ == "__main__":
    unittest.main()
