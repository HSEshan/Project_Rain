"""Refusing requests that another site made a browser send.

A browser attaches cookies by itself, so a request that changes something cannot
be trusted for having the right cookie. It also has to come from one of our own
pages. Browsers always put `Origin` on such a request, and a page cannot forge it.
"""

from fastapi import HTTPException, Request, status
from src.core.config import settings

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _refuse() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="This request came from another site",
    )


def require_own_origin(request: Request) -> None:
    """For a request whose only credential is a cookie."""
    if request.method in SAFE_METHODS:
        return
    if request.headers.get("origin") not in settings.cors_origins:
        raise _refuse()


def refuse_other_sites(request: Request) -> None:
    """For signing in and out, where there is no session to check yet.

    Without this, a page elsewhere could sign a visitor in to an account of its
    choosing and read what they then write there. A client that is not a browser
    sends neither header and is allowed: it has no cookies to abuse.
    """
    origin = request.headers.get("origin")
    if origin is not None:
        if origin not in settings.cors_origins:
            raise _refuse()
    elif request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise _refuse()
