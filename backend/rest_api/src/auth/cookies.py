"""Where a session lives in a browser, and why it lives there.

**No script on the page can read either token.** Both are `httpOnly`. The access
token goes with every request and expires in an hour. The refresh token, which can
renew a session for 30 days, is only sent to `/api/auth`, so it travels far less.

A browser attaches cookies whoever caused the request, so one that changes
something must also come from one of our own pages (`src/auth/origin.py`).

Same-origin does the rest of the work. Caddy serves the app and proxies
`/api/*` to rest_api on one origin, so the cookie is a first-party cookie the
browser attaches on its own — no `withCredentials`, and no reliance on the
CORS configuration. CORS is an explicit allowlist (`CORS_ALLOWED_ORIGINS`):
it used to be `*` with credentials, which Starlette answers by echoing any
Origin, so a sibling `*.eshanhs.dev` page (same-site, so Lax sends the cookie)
could call /auth/refresh and read the new token.
"""

from datetime import datetime, timezone

from fastapi import Response
from libs.cookies import access_cookie_name
from src.auth.schemas import Token
from src.core.config import ENVIRONMENT, settings

REFRESH_COOKIE_NAME = "rain_refresh"
ACCESS_COOKIE_NAME = access_cookie_name(settings.ENVIRONMENT.value)

# A readable marker that says "this browser has a session", and nothing else.
#
# It exists because the refresh cookie is unreadable by design, and the client
# needs to know whether asking is worth it. Without it the app has to attempt a
# refresh on every cold start to find out, including for the anonymous visitor
# who has just opened the public landing page — one wasted request and one 401
# in the console for everyone who has never signed in.
#
# It carries no value and authenticates nothing: it is written and cleared
# alongside the refresh cookie and with the same expiry, so the two cannot
# disagree, and forging it buys an attacker a 401 they could have had anyway.
SESSION_HINT_COOKIE = "rain_session"

# Scoped to the auth routes, so the token is not attached to every API request
# the app makes. The path is the one the *browser* uses: Caddy's `handle_path`
# strips `/api` before rest_api sees it, but cookie matching happens in the
# browser against the URL it requested. Change this and the refresh cookie
# silently stops being sent.
REFRESH_COOKIE_PATH = "/api/auth"


def _secure() -> bool:
    """`Secure` everywhere but development, which is served over plain http.

    Hard-coding `secure=True` would be the safer-looking choice and would break
    the dev stack completely: the browser would accept the cookie on
    `http://localhost:8080` and never send it back, so every refresh would fail
    with a missing token and no error anywhere explaining it.
    """
    return settings.ENVIRONMENT is not ENVIRONMENT.DEVELOPMENT


def set_session_cookies(
    response: Response, access: Token, refresh_token: str, refresh_expires_at: datetime
) -> None:
    """Everything a browser needs for one session, after a sign-in or a renewal."""
    set_refresh_cookie(response, refresh_token, refresh_expires_at)
    response.set_cookie(
        ACCESS_COOKIE_NAME,
        access.access_token,
        expires=datetime.fromtimestamp(access.expires_at, timezone.utc),
        path="/",
        httponly=True,
        secure=_secure(),
        samesite="lax",
    )


def clear_session_cookies(response: Response) -> None:
    clear_refresh_cookie(response)
    response.delete_cookie(
        ACCESS_COOKIE_NAME, path="/", httponly=True, secure=_secure(), samesite="lax"
    )


def set_refresh_cookie(response: Response, token: str, expires_at: datetime) -> None:
    """Sets the hint as well. They are written together so they cannot disagree."""
    set_session_hint(response, expires_at)
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        expires=expires_at,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_secure(),
        # `lax` rather than `strict`: the app is same-origin so `strict` would
        # also work today, but `lax` is what keeps a refresh working when the
        # user arrives from a link somewhere else, and it is not a state-changing
        # GET that a third party could trigger.
        samesite="lax",
    )


def set_session_hint(response: Response, expires_at: datetime) -> None:
    """Readable on every path, because any page may need to ask."""
    response.set_cookie(
        SESSION_HINT_COOKIE,
        "1",
        expires=expires_at,
        path="/",
        httponly=False,
        secure=_secure(),
        samesite="lax",
    )


def clear_refresh_cookie(response: Response) -> None:
    """Must repeat path, secure and samesite: a delete only matches a cookie
    with the same attributes, and a mismatched one leaves the original in
    place while looking like it worked."""
    response.delete_cookie(
        REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_secure(),
        samesite="lax",
    )
    response.delete_cookie(
        SESSION_HINT_COOKIE,
        path="/",
        httponly=False,
        secure=_secure(),
        samesite="lax",
    )
