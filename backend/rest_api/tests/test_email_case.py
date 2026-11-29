"""Signing in by email must not depend on the case the address was typed in.

Found in the 2026-11-28 review. Sign-in lowercased the address it was given,
but registration stored it as typed (`EmailStr` lowercases only the domain),
so someone who registered as `John@x.com` could never sign in by email, and
`John@` and `john@` could be registered as two accounts.

Fixed without touching stored rows: new addresses are stored lowercase, and the
lookup falls back to a case-insensitive match for rows registered before that.
"""

import pytest
from fastapi.security import OAuth2PasswordRequestForm
from libs.db import User, generate_id
from pydantic import ValidationError
from sqlalchemy import select
from src.auth.schemas import UserCreate
from src.auth.service import AuthService
from src.utils.exceptions import AlreadyExistsException, UnauthorizedException
from src.utils.hashing import get_password_hash
from tests.service_db import run, world

PASSWORD = "Str0ng!pass"


async def stored(w, email, username):
    """A row as an older registration left it: email exactly as typed."""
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
def test_an_older_mixed_case_account_signs_in_however_it_is_typed(typed):
    async def scenario():
        async with world() as w:
            await stored(w, "John@x.test", "john")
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
            await stored(w, "John@x.test", "john")
            with pytest.raises(UnauthorizedException):
                await w.call(AuthService, "login_user", form("john@x.test", "Wr0ng!pass"))

    run(scenario())


def test_an_address_cannot_be_registered_again_in_another_case():
    async def scenario():
        async with world() as w:
            await stored(w, "John@x.example.com", "john")
            with pytest.raises(AlreadyExistsException):
                await w.call(AuthService, "register_user", new_user("john@x.example.com"))
            with pytest.raises(AlreadyExistsException):
                await w.call(AuthService, "register_user", new_user("JOHN@x.example.com"))
            assert len(await w.scalars(select(User.id))) == 1

    run(scenario())


def test_existing_case_duplicates_keep_the_exact_match():
    """Two accounts that differ only by case, from before normalisation.

    The lowercase one has always been able to sign in and still can. The other
    could not before and still cannot: picking one of two accounts for the same
    address would check one person's password against the other's account.
    """

    async def scenario():
        async with world() as w:
            await stored(w, "john@x.test", "lower")
            await stored(w, "John@x.test", "upper")
            token = await signs_in_as(w, "JOHN@x.test")
            assert token
            async with w.session() as db:
                found = await AuthService(db).get_user_by_email("john@x.test")
            assert found.username == "lower"

    run(scenario())


def test_ambiguous_case_duplicates_sign_in_as_nobody():
    async def scenario():
        async with world() as w:
            await stored(w, "John@x.test", "one")
            await stored(w, "JOHN@x.test", "two")
            with pytest.raises(UnauthorizedException):
                await w.call(AuthService, "login_user", form("john@x.test"))

    run(scenario())
