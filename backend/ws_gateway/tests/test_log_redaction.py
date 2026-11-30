"""No access token or email reaches the gateway's logs.

Found in the 2026-11-28 review (L3). The client sends its access JWT in the
websocket's query string, and uvicorn logs the path with it, on `uvicorn.error`
for the handshake and on `uvicorn.access` for HTTP. The connect log line also
carried `current_user.model_dump()`, email included.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import io
import logging
import logging.config
import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structlog  # noqa: E402
from src.auth.models import CurrentUser  # noqa: E402
from src.core.log_redaction import (  # noqa: E402
    UVICORN_LOGGERS,
    StripQueryStrings,
    install_uvicorn_query_filter,
    strip_query,
)
from src.websocket.manager import WebsocketManager  # noqa: E402
from test_routing_race import CHANNELS, ENDPOINT, FakeRedis  # noqa: E402
from uvicorn.config import LOGGING_CONFIG  # noqa: E402

TOKEN = "eyJhbGciOiJIUzI1NiJ9.secret-looking.payload"


class StripQuery(unittest.TestCase):
    def test_strips_a_query(self):
        self.assertEqual(strip_query(f"/ws/?token={TOKEN}"), "/ws/")

    def test_leaves_everything_else(self):
        for value in ("/health", "127.0.0.1:5000", 200, None, "a?b", ("x",)):
            self.assertEqual(strip_query(value), value)


class UvicornLogLines(unittest.TestCase):
    """Through uvicorn's own logging config and formatters, as in the container."""

    def setUp(self):
        self.saved = {
            name: (logging.getLogger(name).handlers[:], logging.getLogger(name).filters[:])
            for name in ("uvicorn", *UVICORN_LOGGERS)
        }
        logging.config.dictConfig(LOGGING_CONFIG)
        install_uvicorn_query_filter()
        # Install twice: uvicorn's --reload imports the app more than once
        install_uvicorn_query_filter()
        self.out = io.StringIO()
        # `uvicorn.error` has no handler of its own: it propagates to `uvicorn`
        for name in ("uvicorn", *UVICORN_LOGGERS):
            for handler in logging.getLogger(name).handlers:
                handler.setStream(self.out)

    def tearDown(self):
        for name, (handlers, filters) in self.saved.items():
            logger = logging.getLogger(name)
            logger.handlers[:] = handlers
            logger.filters[:] = filters

    def test_installs_once(self):
        for name in UVICORN_LOGGERS:
            filters = logging.getLogger(name).filters
            self.assertEqual(
                sum(isinstance(f, StripQueryStrings) for f in filters), 1, name
            )

    def test_websocket_handshake_line(self):
        # The exact call in uvicorn/protocols/websockets/websockets_impl.py
        logging.getLogger("uvicorn.error").info(
            '%s - "WebSocket %s" [accepted]', "203.0.113.7:51000", f"/ws/?token={TOKEN}"
        )
        line = self.out.getvalue()
        self.assertIn('"WebSocket /ws/" [accepted]', line)
        self.assertNotIn(TOKEN, line)

    def test_http_access_line(self):
        # The exact call in uvicorn/protocols/http/httptools_impl.py
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "203.0.113.7:51000",
            "GET",
            f"/ws/?token={TOKEN}",
            "1.1",
            403,
        )
        line = self.out.getvalue()
        self.assertIn('"GET /ws/ HTTP/1.1" 403', line)
        self.assertNotIn(TOKEN, line)


class ConnectLogLine(unittest.IsolatedAsyncioTestCase):
    async def test_logs_the_id_and_not_the_email(self):
        manager = WebsocketManager()
        manager.set_grpc_endpoint(ENDPOINT)
        manager.set_redis_manager(FakeRedis(CHANNELS))
        user = CurrentUser(
            id=str(uuid4()),
            name="someone",
            email="someone@example.test",
            exp=int(time.time()) + 60,
        )

        with structlog.testing.capture_logs() as logs:
            await manager._register(user, object())

        connected = [e for e in logs if e["event"] == "Client connected"]
        self.assertEqual(len(connected), 1)
        self.assertEqual(connected[0]["user"], user.id)
        self.assertNotIn(user.email, repr(logs))


if __name__ == "__main__":
    unittest.main()
