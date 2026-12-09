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

    # The 2026-11-30 review (R-L1): a URL that is not the whole argument
    def test_strips_a_full_url(self):
        for url, kept in (
            (f"ws://203.0.113.7:8000/ws/?token={TOKEN}", "ws://203.0.113.7:8000/ws/"),
            (f"wss://voice.example.test/ws?token={TOKEN}&x=1", "wss://voice.example.test/ws"),
            (f"http://host?token={TOKEN}", "http://host"),
        ):
            self.assertEqual(strip_query(url), kept)

    def test_strips_a_path_inside_a_longer_string(self):
        self.assertEqual(
            strip_query(f'"GET /ws/?token={TOKEN} HTTP/1.1" 403'),
            '"GET /ws/ HTTP/1.1" 403',
        )
        self.assertEqual(
            strip_query(f"GET http://host/ws/?token={TOKEN} HTTP/1.1"),
            "GET http://host/ws/ HTTP/1.1",
        )
        self.assertEqual(
            strip_query(f"rejected 'ws://h/ws?token={TOKEN}', then /a?b=1 and /c?d"),
            "rejected 'ws://h/ws', then /a and /c",
        )

    def test_leaves_unrelated_question_marks(self):
        for value in (
            "Is the socket open? yes",
            "Retry /ws/? no",
            "and/or?maybe",
            "why?",
            "ratio 3/4?x",
            "expected one of a|b|c?",
            "",
        ):
            self.assertEqual(strip_query(value), value)


class FilterRecords(unittest.TestCase):
    """`StripQueryStrings` on records shaped the ways the review listed."""

    def record(self, msg, args):
        return logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, msg, args, None)

    def run_filter(self, record):
        self.assertTrue(StripQueryStrings().filter(record))
        return record.getMessage()

    def test_query_formatted_into_the_message(self):
        line = self.run_filter(self.record(f"connect to ws://h/ws/?token={TOKEN} failed", None))
        self.assertEqual(line, "connect to ws://h/ws/ failed")

    def test_message_query_with_args_is_formatted_first(self):
        # The `%s` sits inside the query that goes: dropping it from the
        # template alone would leave an argument with nowhere to go
        record = self.record("%s - GET /ws/?token=%s done", ("203.0.113.7", TOKEN))
        self.assertEqual(self.run_filter(record), "203.0.113.7 - GET /ws/ done")

    def test_dict_args(self):
        record = self.record("%(path)s %(code)d", None)
        record.args = {"path": f"/ws/?token={TOKEN}", "code": 403}
        self.assertEqual(self.run_filter(record), "/ws/ 403")

    def test_tuple_keeps_its_shape(self):
        record = self.record("%s %s %d", ("GET", f"http://host/ws/?token={TOKEN}", 200))
        self.run_filter(record)
        self.assertEqual(record.args, ("GET", "http://host/ws/", 200))

    def test_unrelated_record_is_untouched(self):
        args = ("someone", 3)
        record = self.record("Is %s still there? attempt %d", args)
        self.run_filter(record)
        self.assertEqual(record.msg, "Is %s still there? attempt %d")
        self.assertEqual(record.args, args)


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
