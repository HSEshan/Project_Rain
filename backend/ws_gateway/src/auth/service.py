import structlog
from fastapi import WebSocket, WebSocketException, status
import jwt
from jwt import PyJWTError
from src.auth.models import CurrentUser
from src.core.config import settings

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM

# Written by the client (`frontend/src/auth/tokenStore.ts`)
ACCESS_TOKEN_COOKIE = "token"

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


def access_token_from(websocket: WebSocket, query_token: str | None) -> str:
    """The access token this connection presents, or a 1008 refusal.

    The browser attaches the access cookie to the upgrade by itself, for a page
    on any site that opens a socket here, so the cookie only counts when
    `Origin` is one of ours (cross-site websocket hijacking). A page cannot
    forge `Origin`, and a browser always sends it, so a missing one is refused.

    `?token=` is how tabs loaded before the cookie was used still connect. It
    needs no Origin check, because only a page that can already read the token
    can send it. It goes away in the release after this one (Phase 26 C1).
    """
    if query_token:
        return query_token

    origin = websocket.headers.get("origin")
    if origin not in settings.allowed_origins:
        logger.warning("Websocket refused: origin not allowed", origin=origin)
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed"
        )

    token = _first_cookie(websocket, ACCESS_TOKEN_COOKIE)
    if not token:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Not signed in"
        )
    return token


async def get_current_user_ws(token: str) -> CurrentUser:
    try:
        # rest_api's create_access_token always sets exp and sub; a token
        # without exp would otherwise never expire (and never get the
        # expiry-close timer), so refuse it like any other bad token.
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]}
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
            id=str(id), name=name, email=email, exp=exp, session_id=payload.get("sid")
        )
    except PyJWTError as e:
        logger.error(f"Error verifying user: {e}")
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Could not verify token"
        )
