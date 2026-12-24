"""The access cookie opens a socket only for a page on one of our origins.

A browser attaches cookies to a websocket upgrade whichever site opened it, and
CORS does not apply to websockets. Without the Origin check, any page a signed-in
user visits could open a socket as them and read their messages.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jwt  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from src.api import router as router_module  # noqa: E402
from src.api.router import router  # noqa: E402
from src.auth.service import ACCESS_COOKIE_NAME, OLD_ACCESS_COOKIE_NAME  # noqa: E402
from src.core.config import Settings, settings  # noqa: E402
from src.websocket.manager import websocket_manager  # noqa: E402

OURS = "https://app.example.test"


def token(user_id: str) -> str:
    return jwt.encode(
        {
            "sub": f"{user_id}@example.test",
            "name": user_id,
            "id": user_id,
            "exp": int(time.time()) + 60,
            "sid": f"{user_id}-laptop",
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )


class CookieAuth(unittest.IsolatedAsyncioTestCase):
    """Through the real ASGI app, so the headers are parsed as in production.

    Driven by hand: `TestClient` needs httpx, which this image does not ship.
    """

    async def asyncSetUp(self):
        self.connected = []

        async def add_client(current_user, websocket, hold):
            self.connected.append(current_user.id)
            await websocket.accept()
            return True

        async def remove_client(user_id, websocket):
            await asyncio.sleep(0)

        async def ready_frame(user_id, redis):
            return {}

        for target, name, value in (
            (websocket_manager, "add_client", add_client),
            (websocket_manager, "remove_client", remove_client),
            (
                websocket_manager,
                "redis_manager",
                mock.Mock(redis=mock.Mock(exists=mock.AsyncMock(return_value=0))),
            ),
            (router_module, "ready_frame", ready_frame),
            (settings, "CORS_ALLOWED_ORIGINS", OURS),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.app = FastAPI()
        self.app.include_router(router)

    async def connect(self, query="", origin=None, cookie=None, name=ACCESS_COOKIE_NAME) -> dict:
        """Open a socket, hang up, and return the server's first answer."""
        headers = []
        if origin is not None:
            headers.append((b"origin", origin.encode()))
        if cookie is not None:
            headers.append((b"cookie", f"{name}={cookie}".encode()))
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/",
            "raw_path": b"/",
            "root_path": "",
            "query_string": query.encode(),
            "headers": headers,
            "subprotocols": [],
        }
        incoming = iter(
            [{"type": "websocket.connect"}, {"type": "websocket.disconnect", "code": 1000}]
        )
        answers = []

        async def receive():
            return next(incoming)

        async def send(message):
            answers.append(message)

        await self.app(scope, receive, send)
        return answers[0]

    async def assert_accepted(self, **kwargs):
        answer = await self.connect(**kwargs)
        self.assertEqual(answer["type"], "websocket.accept")
        self.assertEqual(self.connected, ["alice"])

    async def assert_refused(self, **kwargs):
        answer = await self.connect(**kwargs)
        self.assertEqual((answer["type"], answer.get("code")), ("websocket.close", 1008))
        self.assertEqual(self.connected, [])

    async def test_the_cookie_is_accepted_from_our_origin(self):
        await self.assert_accepted(origin=OURS, cookie=token("alice"))

    async def test_the_cookie_is_refused_from_any_other_origin(self):
        for origin in (
            "https://evil.example.test",
            "https://app.example.test.evil.test",
            "http://app.example.test",
            "https://app.example.test:8443",
            "null",
            "",
        ):
            with self.subTest(origin=origin):
                await self.assert_refused(origin=origin, cookie=token("alice"))

    async def test_the_cookie_is_refused_without_an_origin(self):
        await self.assert_refused(cookie=token("alice"))

    async def test_of_two_token_cookies_the_first_counts(self):
        # rest_api reads the first too, so both services agree who this is
        await self.assert_accepted(
            origin=OURS, cookie=f"{token('alice')}; other=1; {ACCESS_COOKIE_NAME}={token('mallory')}"
        )

    async def test_no_credentials_is_refused(self):
        await self.assert_refused(origin=OURS)

    async def test_a_bad_cookie_is_refused(self):
        await self.assert_refused(origin=OURS, cookie="not-a-jwt")

    async def test_a_token_in_the_url_is_not_read(self):
        await self.assert_refused(origin=OURS, query=f"token={token('alice')}")

    async def test_a_tab_loaded_before_the_httponly_cookie_still_connects(self):
        await self.assert_accepted(
            origin=OURS, cookie=token("alice"), name=OLD_ACCESS_COOKIE_NAME
        )

    async def test_the_old_cookie_never_wins_over_the_new_one(self):
        # A sibling subdomain can plant the old name, not the new one
        await self.assert_accepted(
            origin=OURS,
            name=OLD_ACCESS_COOKIE_NAME,
            cookie=f"{token('mallory')}; {ACCESS_COOKIE_NAME}={token('alice')}",
        )

    def test_the_default_allows_production(self):
        # An env file without the line must not refuse every browser
        default = Settings.model_fields["CORS_ALLOWED_ORIGINS"].default
        self.assertIn("https://voice.eshanhs.dev", default.split(","))


if __name__ == "__main__":
    unittest.main()
