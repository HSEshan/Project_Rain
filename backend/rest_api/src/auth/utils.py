import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import PyJWTError
from libs.sessions import is_revoked
from pydantic import BaseModel
from src.auth.cookies import ACCESS_COOKIE_NAME
from src.auth.origin import require_own_origin
from src.auth.schemas import Token
from src.core.config import settings
from src.realtime.publisher import realtime_publisher

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM

# Optional: a browser sends its cookie instead
oauth2_bearer = OAuth2PasswordBearer(tokenUrl="api/auth/login", auto_error=False)

# 48 bytes of `secrets`, which urlsafe-base64s to 64 characters. Long enough
# that the only way to hold one is to have been given it, which is what lets
# the database store a plain SHA-256 of it instead of a slow hash.
REFRESH_TOKEN_BYTES = 48


def generate_refresh_token() -> str:
    """The value the browser gets. It is never written down anywhere else."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(token: str) -> str:
    """What the database stores: hex SHA-256, so 64 characters exactly.

    Fast on purpose. bcrypt slows down guessing a secret a person chose; this
    secret is 48 random bytes, so there is nothing to guess and the only thing
    a slow hash would buy is ~60ms on every refresh in the app.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_access_token(
    id: str,
    email: str,
    name: str,
    expires_delta: timedelta | None = None,
    *,
    session_id: str | None = None,
    demo: bool = False,
) -> Token:
    encode = {"sub": email, "id": id, "name": name}
    if session_id is not None:
        # The refresh token family. What lets one sign-in be ended at once
        # without touching the user's others (`libs.sessions`).
        encode["sid"] = session_id
    if demo:
        # One account, many visitors: limits count each session (`limit_key`)
        encode["demo"] = True
    # 300 minutes until Phase 15, because the access token *was* the session:
    # nothing could renew it, so its lifetime was how long someone could use
    # the app. With rotation behind it the number means something narrower —
    # how long a copied access token keeps working — and it is configurable
    # rather than a literal buried in a default argument.
    lifetime = expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_MINUTES)
    expire_time = datetime.now(timezone.utc) + lifetime
    expires_at = int(expire_time.timestamp())
    encode["exp"] = expires_at

    token = jwt.encode(payload=encode, key=SECRET_KEY, algorithm=ALGORITHM)
    return Token(
        access_token=token,
        token_type="bearer",
        user_id=id,
        username=name,
        expires_at=expires_at,
    )


class CurrentUser(BaseModel):
    email: str
    name: str
    id: str
    session_id: str | None = None
    is_demo: bool = False

    @property
    def limit_key(self) -> str:
        """Who a rate limit counts. The demo account is shared, so there it is the
        session: one visitor must not use up the next one's."""
        return self.session_id if self.is_demo and self.session_id else self.id


def session_of(token: str | None) -> tuple[str, str] | None:
    """The user and session an access token still speaks for, or None."""
    try:
        payload = jwt.decode(token or "", SECRET_KEY, algorithms=[ALGORITHM])
    except PyJWTError:
        return None
    user_id, session_id = payload.get("id"), payload.get("sid")
    return (user_id, session_id) if user_id and session_id else None


async def get_current_user(
    request: Request,
    bearer: Annotated[str | None, Depends(oauth2_bearer)],
) -> CurrentUser:
    # The header is for clients without cookies, and only something that already
    # holds the token can send it. A cookie the browser attached proves less.
    token = bearer
    if token is None:
        token = request.cookies.get(ACCESS_COOKIE_NAME)
        if token is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
            )
        require_own_origin(request)
    try:
        # Every session's token carries all three. One without `exp` would stay
        # valid forever, and one without `sid` could not be ended by signing out.
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "sid"]},
        )
        email = payload.get("sub")
        name = payload.get("name")
        id = payload.get("id")
        if not email or not id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Token"
            )

    except PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not verify user"
        )
    if await is_revoked(realtime_publisher.redis, payload["sid"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Session ended"
        )
    return CurrentUser(
        email=email,
        name=name,
        id=id,
        session_id=payload["sid"],
        is_demo=payload.get("demo", False),
    )


user_dependency = Annotated[CurrentUser, Depends(get_current_user)]


def parse_login_method(login: str) -> str:
    if "@" in login and "." in login:
        return "email"
    else:
        return "username"
