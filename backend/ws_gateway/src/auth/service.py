import jwt
import structlog
from fastapi import WebSocket, WebSocketException, status
from jwt import PyJWTError
from libs.cookies import access_cookie_name
from src.auth.models import CurrentUser
from src.core.config import settings

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM

ACCESS_COOKIE_NAME = access_cookie_name(settings.ENVIRONMENT)
# Written by the page itself until 2026-12. Read for one more release, for tabs
# loaded before rest_api set the cookie above.
OLD_ACCESS_COOKIE_NAME = "token"

logger = structlog.get_logger()


def _first_cookie(websocket: WebSocket, name: str) -> str | None:
    """The first cookie of that name, which is the one the client reads.

    `websocket.cookies` keeps the last. They differ when a sibling subdomain has
    set the same name for the parent domain, and then REST and the socket would
    use two different tokens.
    """
    for pair in websocket.headers.get("cookie", "").split(";"):
        key, _, value = pair.strip().partition("=")
        if key == name:
            return value
    return None


def access_token_from(websocket: WebSocket) -> str:
    """The access token this connection presents, or a 1008 refusal.

    The browser attaches the access cookie to the upgrade by itself, for a page
    on any site that opens a socket here, so the cookie only counts when
    `Origin` is one of ours (cross-site websocket hijacking). A page cannot
    forge `Origin`, and a browser always sends it, so a missing one is refused.
    """
    origin = websocket.headers.get("origin")
    if origin not in settings.allowed_origins:
        logger.warning("Websocket refused: origin not allowed", origin=origin)
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed"
        )

    token = _first_cookie(websocket, ACCESS_COOKIE_NAME) or _first_cookie(
        websocket, OLD_ACCESS_COOKIE_NAME
    )
    if not token:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Not signed in"
        )
    return token


async def get_current_user_ws(token: str) -> CurrentUser:
    try:
        # Every session's token carries all three. One without `exp` would never
        # expire, and one without `sid` could not be ended by signing out.
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "sid"]},
        )
        email = payload.get("sub")
        name = payload.get("name")
        id = payload.get("id")
        exp = payload.get("exp")
        if not email or not id:
            raise WebSocketException(
                code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token payload"
            )
        return CurrentUser(
            id=str(id),
            name=name,
            email=email,
            exp=exp,
            session_id=payload["sid"],
            is_demo=payload.get("demo", False),
        )
    except PyJWTError as e:
        logger.error(f"Error verifying user: {e}")
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Could not verify token"
        )
