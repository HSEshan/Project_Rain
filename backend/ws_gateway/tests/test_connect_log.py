"""The log line for a connect names the user by id, never by email.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structlog
from src.auth.models import CurrentUser
from src.websocket.manager import WebsocketManager
from test_routing_race import CHANNELS, FakeBus, FakeRedis


class ConnectLogLine(unittest.IsolatedAsyncioTestCase):
    async def test_logs_the_id_and_not_the_email(self):
        manager = WebsocketManager()
        manager.set_bus(FakeBus())
        manager.set_redis_manager(FakeRedis(CHANNELS))
        user = CurrentUser(
            id=str(uuid4()),
            name="someone",
            email="someone@example.test",
            exp=int(time.time()) + 60,
            session_id="laptop",
        )

        with structlog.testing.capture_logs() as logs:
            await manager._register(user, object())

        connected = [e for e in logs if e["event"] == "Client connected"]
        self.assertEqual(len(connected), 1)
        self.assertEqual(connected[0]["user"], user.id)
        self.assertNotIn(user.email, repr(logs))


if __name__ == "__main__":
    unittest.main()
