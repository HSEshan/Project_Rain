"""Signing in by email must not depend on the case the address was typed in.

Found in the 2026-11-28 review. Sign-in lowercased the address it was given,
but registration stored it as typed (`EmailStr` lowercases only the domain),
so someone who registered as `John@x.com` could never sign in by email, and
`John@` and `john@` could be registered as two accounts.

Addresses are stored lowercase, and the database refuses any other.
"""

import pytest
from fastapi.security import OAuth2PasswordRequestForm
from libs.db import User, generate_id
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.auth.schemas import UserCreate
from src.auth.service import AuthService
from src.utils.exceptions import AlreadyExistsException, UnauthorizedException
from src.utils.hashing import get_password_hash
from tests.service_db import run, world

PASSWORD = "Str0ng!pass"


async def stored(w, email, username):
    """A row written without registering, so nothing has lowercased its email."""
    async with w.session() as db:
        db.add(
            User(
                id=generate_id(),
                username=username,
                email=email,
                password_hash=await get_password_hash(PASSWORD),
            )
        )
        await db.commit()


def form(login, password=PASSWORD):
    return OAuth2PasswordRequestForm(username=login, password=password)


async def signs_in_as(w, login) -> str:
    session = await w.call(AuthService, "login_user", form(login))
    return session.access_token.access_token


def new_user(email, username="newcomer"):
    return UserCreate(username=username, email=email, password=PASSWORD)


def test_registration_stores_the_address_lowercase():
    assert new_user("John.Smith@Example.COM").email == "john.smith@example.com"


def test_registration_still_rejects_a_bad_address():
    with pytest.raises(ValidationError):
        new_user("not an address")


@pytest.mark.parametrize("typed", ["John@x.test", "john@x.test", "JOHN@X.TEST"])
def test_signing_in_ignores_the_case_that_was_typed(typed):
    async def scenario():
        async with world() as w:
            await stored(w, "john@x.test", "john")
            assert await signs_in_as(w, typed)

    run(scenario())


def test_a_new_account_signs_in_with_the_case_it_registered_with():
    async def scenario():
        async with world() as w:
            created = await w.call(AuthService, "register_user", new_user("Mixed@Case.example.com"))
            assert created.email == "mixed@case.example.com"
            assert await signs_in_as(w, "MIXED@case.example.com")

    run(scenario())


def test_the_wrong_password_is_still_refused():
    async def scenario():
        async with world() as w:
            await stored(w, "john@x.test", "john")
            with pytest.raises(UnauthorizedException):
                await w.call(AuthService, "login_user", form("john@x.test", "Wr0ng!pass"))

    run(scenario())


def test_an_address_cannot_be_registered_again_in_another_case():
    async def scenario():
        async with world() as w:
            await stored(w, "john@x.example.com", "john")
            with pytest.raises(AlreadyExistsException):
                await w.call(AuthService, "register_user", new_user("john@x.example.com"))
            with pytest.raises(AlreadyExistsException):
                await w.call(AuthService, "register_user", new_user("JOHN@x.example.com"))
            assert len(await w.scalars(select(User.id))) == 1

    run(scenario())


def test_the_database_refuses_a_mixed_case_address():
    async def scenario():
        async with world() as w:
            with pytest.raises(IntegrityError):
                await stored(w, "John@x.test", "john")

    run(scenario())
