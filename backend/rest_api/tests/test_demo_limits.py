"""Anyone can be the demo user, so it must not reach a real account."""

from unittest.mock import AsyncMock

import pytest
from src.auth.schemas import USERNAME_MAX_LENGTH, UserCreate
from src.auth.service import AuthService
from src.auth.utils import CurrentUser, get_current_user
from src.demo.data import DEMO, DEMO_EMAIL, DEMO_USERNAME
from src.demo.limits import refuse_demo_contact
from src.friendship.service import FriendshipService
from src.guild.invite_links import get_invite_link_service
from src.guild.service import get_guild_service
from src.utils.exceptions import AlreadyExistsException, ForbiddenException
from src.voice import service as voice
from tests.conftest import override_dependency
from tests.service_db import run, side_effects, world  # noqa: F401

GUILD = "00000000-0000-4000-8000-000000000001"


def demo_user(session="visit-1"):
    return CurrentUser(
        id=GUILD, name=DEMO_USERNAME, email=DEMO_EMAIL, session_id=session, is_demo=True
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


def test_friend_requests_do_not_cross_between_the_demo_and_real_people(side_effects):
    async def scenario():
        async with world() as w:
            demo, alice, bob = [await w.user(n) for n in (DEMO_USERNAME, "alice", "bob")]
            for sender, to in ((demo, "alice"), (alice, DEMO_USERNAME)):
                with pytest.raises(ForbiddenException):
                    await w.call(FriendshipService, "create_friend_request", sender, to)
            await w.call(FriendshipService, "create_friend_request", alice, "bob")

    run(scenario())


def test_the_demo_user_may_befriend_the_seeded_cast():
    refuse_demo_contact(DEMO_USERNAME, DEMO.companions[0].username)


def test_two_demo_visitors_do_not_share_a_limit():
    assert demo_user("visit-1").limit_key != demo_user("visit-2").limit_key
    real = CurrentUser(id="u", name="a", email="a@x.test", session_id="s")
    assert real.limit_key == "u"


def test_the_token_says_when_it_is_the_demo_account():
    from src.auth.utils import SECRET_KEY, ALGORITHM
    import jwt

    async def claims_for(w, name, email):
        from libs.db import User
        person = await w.user(name)
        async with w.session() as db:
            row = await db.get(User, person.id)
            row.email = email
            issued = await AuthService(db).issue_session(row)
        return jwt.decode(issued.access_token.access_token, SECRET_KEY, algorithms=[ALGORITHM])

    async def scenario():
        async with world() as w:
            assert (await claims_for(w, "demo", DEMO_EMAIL))["demo"] is True
            assert "demo" not in await claims_for(w, "alice", "alice@example.test")

    run(scenario())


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


def test_a_username_has_a_longest_length():
    ok = dict(email="e@example.com", password="Passw0rd!")
    UserCreate(username="a" * USERNAME_MAX_LENGTH, **ok)
    with pytest.raises(ValueError, match="at most 32"):
        UserCreate(username="a" * (USERNAME_MAX_LENGTH + 1), **ok)
