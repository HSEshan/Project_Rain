"""Two requests at the same moment both pass the service's check. The database decides."""

import asyncio

import pytest
from libs.db import ChannelMember, ChannelType, FriendRequest, User
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.auth.schemas import UserCreate
from src.auth.service import AuthService
from src.friendship.repository import FriendshipRepository
from src.friendship.schemas import FriendRequestCreate
from src.utils.exceptions import AlreadyExistsException
from tests.service_db import run
from tests.test_membership_races_postgres import pytestmark, scratch  # noqa: F401

PASSWORD = "Str0ng!pass"


@pytest.mark.parametrize(
    "first, second",
    [
        (("Foo", "a@example.com"), ("foo", "b@example.com")),
        (("foo", "A@example.com"), ("bar", "a@example.com")),
    ],
    ids=["username", "email"],
)
def test_registering_the_same_thing_at_once(first, second, monkeypatch):
    async def scenario():
        async with scratch() as w:
            both_checked = asyncio.Barrier(2)

            async def hash_after_both_checked(_password):
                await both_checked.wait()
                return "hash"

            monkeypatch.setattr("src.auth.service.get_password_hash", hash_after_both_checked)

            async def register(name, email):
                async with w.session() as db:
                    return await AuthService(db).register_user(
                        UserCreate(username=name, email=email, password=PASSWORD)
                    )

            results = await asyncio.wait_for(
                asyncio.gather(register(*first), register(*second), return_exceptions=True), 15
            )
            assert [type(r) for r in results].count(AlreadyExistsException) == 1, results
            assert len(await w.scalars(select(User.id))) == 1

    run(scenario())


@pytest.mark.parametrize("crossed", [True, False])
def test_two_requests_between_the_same_people_at_once(crossed, monkeypatch):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            both_checked = asyncio.Barrier(2)
            check = FriendshipRepository.get_friendship_by_user_ids

            async def check_then_wait(*args):
                found = await check(*args)
                await both_checked.wait()
                return found

            monkeypatch.setattr(
                FriendshipRepository, "get_friendship_by_user_ids", staticmethod(check_then_wait)
            )

            async def ask(sender, name):
                async with w.session() as db, db.begin():
                    await FriendshipRepository.create_friend_request(
                        db, FriendRequestCreate(from_user_id=str(sender.id), to_username=name)
                    )

            other = ask(b, "alice") if crossed else ask(a, "bob")
            results = await asyncio.wait_for(
                asyncio.gather(ask(a, "bob"), other, return_exceptions=True), 15
            )
            assert [type(r) for r in results].count(AlreadyExistsException) == 1, results
            assert len(await w.scalars(select(FriendRequest.id))) == 1

    run(scenario())


def test_a_second_membership_is_refused():
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            channel = await w.channel(ChannelType.DM, a, b)
            channel_id = getattr(channel, "id", channel)
            with pytest.raises(IntegrityError):
                async with w.session() as db, db.begin():
                    db.add(ChannelMember.joining(channel_id, a.id))

    run(scenario())
