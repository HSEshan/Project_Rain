"""Opening a socket the way a browser does: our Origin, the token in a cookie."""

import asyncio

from src.api import routes as router
from src.auth.service import ACCESS_COOKIE_NAME
from src.core.config import settings


def open_as(socket, token: str):
    """`websocket_endpoint` for a fake socket that carries this access token."""
    # The app has one event loop, a test run has one per test, and a semaphore
    # stays with the first loop that had to wait for it
    if router._turns._loop not in (None, asyncio.get_running_loop()):
        router._turns = asyncio.Semaphore(router.MAX_CONNECTING)
    socket.headers = {
        "origin": settings.allowed_origins[0],
        "cookie": f"{ACCESS_COOKIE_NAME}={token}",
    }
    return router.websocket_endpoint(socket)
