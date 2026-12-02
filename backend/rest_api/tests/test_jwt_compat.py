"""Tokens minted by python-jose still verify after the move to PyJWT, and back.

Access tokens live up to ACCESS_TOKEN_MINUTES, so at deploy time there are
jose-minted tokens in browsers and, during a rolling restart, a gateway that may
still be on jose. Both directions have to hold for that window.

Skipped when python-jose is not installed, which is the normal case: it is no
longer a requirement. Install it into a throwaway venv to run this.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from src.auth.utils import ALGORITHM, SECRET_KEY, create_access_token, get_current_user
from tests.service_db import run

jose_jwt = pytest.importorskip("jose.jwt")


def jose_token(lifetime: timedelta, **extra) -> str:
    claims = {"sub": "a@example.test", "id": "u1", "name": "a", **extra}
    claims["exp"] = datetime.now(timezone.utc) + lifetime
    return jose_jwt.encode(claims=claims, key=SECRET_KEY, algorithm=ALGORITHM)


def test_a_jose_token_verifies_with_pyjwt():
    user = run(get_current_user(jose_token(timedelta(minutes=5))))
    assert (user.email, user.id, user.name) == ("a@example.test", "u1", "a")


def test_an_expired_jose_token_is_refused():
    with pytest.raises(HTTPException) as e:
        run(get_current_user(jose_token(timedelta(seconds=-5))))
    assert e.value.status_code == 401
    with pytest.raises(jwt.ExpiredSignatureError):
        jwt.decode(jose_token(timedelta(seconds=-5)), SECRET_KEY, algorithms=[ALGORITHM])


def test_a_pyjwt_token_verifies_with_jose():
    token = run(create_access_token("u1", "a@example.test", "a")).access_token
    claims = jose_jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    assert {k: claims[k] for k in ("sub", "id", "name")} == {
        "sub": "a@example.test",
        "id": "u1",
        "name": "a",
    }
    assert isinstance(claims["exp"], int)
    assert jwt.get_unverified_header(token) == {"alg": ALGORITHM, "typ": "JWT"}
