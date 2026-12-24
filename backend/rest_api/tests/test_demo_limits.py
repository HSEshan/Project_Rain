"""Anyone can be the demo user, so it must not reach a real account."""

from unittest.mock import AsyncMock

import pytest
from libs.db import User
from libs.demo import DEMO_EMAIL
from sqlalchemy import update
from src.auth.schemas import USERNAME_MAX_LENGTH, UserCreate
from src.auth.service import AuthService
from src.auth.utils import CurrentUser, get_current_user
from src.demo.data import DEMO, DEMO_USERNAME
from src.demo.limits import refuse_demo_contact
from src.friendship.service import FriendshipService
from src.guild.invite_links import get_invite_link_service
from src.guild.service import GuildService, get_guild_service
from src.utils.exceptions import AlreadyExistsException, ForbiddenException
from src.voice import service as voice
from tests.conftest import override_dependency
from tests.service_db import run, side_effects, world  # noqa: F401

GUILD = "00000000-0000-4000-8000-000000000001"


def demo_user(session="visit-1"):
    return CurrentUser(
        id=GUILD, name=DEMO_USERNAME, email=DEMO_EMAIL, session_id=session
    )


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", f"/guilds/{GUILD}/invite", {"username": "alice"}),
        ("post", f"/guilds/{GUILD}/invites/{GUILD}/accept", None),
        ("post", f"/guilds/{GUILD}/invite-links", {}),
        ("post", "/invites/some-code/accept", None),
    ],
)
def test_the_demo_user_can_neither_invite_nor_join(test_client, method, path, body):
    service = AsyncMock()
    override_dependency(get_guild_service, lambda: service)
    override_dependency(get_invite_link_service, lambda: service)
    override_dependency(get_current_user, demo_user)
    response = getattr(test_client, method)(path, json=body)
    assert response.status_code == 403, response.text
    assert not service.mock_calls


async def the_demo_user(w, name=DEMO_USERNAME):
    user = await w.user(name)
    async with w.session() as db:
        await db.execute(update(User).where(User.id == user.id).values(email=DEMO_EMAIL))
        await db.commit()
    return user.model_copy(update={"email": DEMO_EMAIL})


# Its name is not always "demo": a real account may have taken it first
@pytest.mark.parametrize("name", [DEMO_USERNAME, "demo_1a2b"])
def test_the_demo_and_real_people_cannot_contact_each_other(side_effects, name):
    async def scenario():
        async with world() as w:
            demo, alice, bob = await the_demo_user(w, name), await w.user("alice"), await w.user("bob")
            for sender, to in ((demo, "alice"), (alice, name)):
                with pytest.raises(ForbiddenException):
                    await w.call(FriendshipService, "create_friend_request", sender, to)
            await w.call(FriendshipService, "create_friend_request", alice, "bob")

            guild = await w.guild(alice)
            for invited in ({"username": name}, {"user_to_invite": demo.id}):
                with pytest.raises(ForbiddenException):
                    await w.call(GuildService, "create_guild_invite", alice, guild, **invited)
            await w.call(GuildService, "create_guild_invite", alice, guild, bob.id)

    run(scenario())


def test_nobody_can_register_an_address_that_belongs_to_the_demo():
    with pytest.raises(ValueError, match="cannot be used"):
        UserCreate(username="mallory", email="m@Rain.Demo", password="Passw0rd!")


def test_the_demo_user_may_befriend_the_seeded_cast():
    refuse_demo_contact(DEMO_EMAIL, DEMO.companions[0].email)


def test_two_demo_visitors_do_not_share_a_limit():
    assert demo_user("visit-1").limit_key != demo_user("visit-2").limit_key
    real = CurrentUser(id="u", name="a", email="a@x.test", session_id="s")
    assert real.limit_key == "u"


@pytest.mark.parametrize("user, may_share", [(demo_user(), False), (CurrentUser(id="u", name="a", email="a@x.test"), True)])
def test_only_the_demo_user_cannot_share_a_screen(monkeypatch, user, may_share):
    issued = {}
    monkeypatch.setattr(voice.settings, "LIVEKIT_API_SECRET", "secret")
    monkeypatch.setattr(voice, "create_join_token", lambda **kw: issued.update(kw) or "t")
    monkeypatch.setattr(voice.voice_roster, "members", AsyncMock(return_value=[]))
    service = voice.VoiceService(AsyncMock())
    service._get_voice_channel = AsyncMock(return_value=type("C", (), {"id": GUILD}))
    run(service.join(user, GUILD))
    assert issued["may_share_screen"] is may_share


def test_a_username_is_taken_whatever_its_case(side_effects):
    async def scenario():
        async with world() as w:
            await w.user("Eshan")
            with pytest.raises(AlreadyExistsException):
                await w.call(
                    AuthService,
                    "register_user",
                    UserCreate(username="eSHAN", email="e@example.com", password="Passw0rd!"),
                )

    run(scenario())


def test_two_older_names_that_differ_in_case_stay_two_accounts(side_effects):
    async def scenario():
        async with world() as w:
            for name in ("Eshan", "eshan"):
                await w.user(name)
            for name in ("Eshan", "eshan"):
                assert (await w.call(AuthService, "get_user_by_username", name)).username == name

    run(scenario())


def test_a_username_has_a_longest_length():
    ok = dict(email="e@example.com", password="Passw0rd!")
    UserCreate(username="a" * USERNAME_MAX_LENGTH, **ok)
    with pytest.raises(ValueError, match="at most 32"):
        UserCreate(username="a" * (USERNAME_MAX_LENGTH + 1), **ok)
