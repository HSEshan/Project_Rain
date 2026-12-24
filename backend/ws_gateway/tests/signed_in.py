"""Opening a socket the way a browser does: our Origin, the token in a cookie."""

from src.api.router import websocket_endpoint
from src.auth.service import ACCESS_COOKIE_NAME
from src.core.config import settings


def open_as(socket, token: str):
    """`websocket_endpoint` for a fake socket that carries this access token."""
    socket.headers = {
        "origin": settings.allowed_origins[0],
        "cookie": f"{ACCESS_COOKIE_NAME}={token}",
    }
    return websocket_endpoint(socket)
