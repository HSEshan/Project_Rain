"""The access cookie: how it is set, and what it may be used for.

A browser sends it with every request, whichever site caused the request, so a
request that changes something has to come from one of our own pages.
"""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from libs.cookies import access_cookie_name
from src.auth import cookies
from src.auth.cookies import ACCESS_COOKIE_NAME
from src.auth.service import AuthService, get_auth_service
from src.auth.utils import create_access_token
from src.channel.service import get_channel_service
from src.core.config import ENVIRONMENT, settings
from src.demo.service import get_demo_service
from src.guild.service import get_guild_service
from src.realtime.publisher import realtime_publisher
from tests.conftest import override_dependency
from tests.service_db import run, side_effects, world
from tests.test_session_rotation import RevocationList, signed_in
from tests.test_sessions import StubAuthService, a_session, set_cookie_header

OURS = settings.cors_origins[0]
EVIL = "https://evil.example.test"


@pytest.fixture()
def cookie():
    token = run(create_access_token("u1", "a@example.test", "a", session_id="s1"))
    return {ACCESS_COOKIE_NAME: token.access_token}


def test_the_access_cookie_is_out_of_reach_of_the_page(test_client):
    override_dependency(get_auth_service, lambda: StubAuthService(a_session()))
    header = set_cookie_header(test_client.post("/auth/refresh"))
    [line] = [line for line in header.splitlines() if line.startswith(ACCESS_COOKIE_NAME)]
    assert "HttpOnly" in line and "Path=/;" in line and "samesite=lax" in line.lower()


def test_in_production_only_this_host_can_set_it(monkeypatch):
    # The browser enforces `__Host-`: Secure, Path=/ and no Domain
    assert access_cookie_name("production").startswith("__Host-")
    monkeypatch.setattr(settings, "ENVIRONMENT", ENVIRONMENT.PRODUCTION)
    assert cookies._secure()


def test_the_cookie_reads_without_an_origin(test_client, cookie):
    override_dependency(
        get_channel_service, lambda: AsyncMock(get_channels=AsyncMock(return_value=[]))
    )
    assert test_client.get("/channels/me", cookies=cookie).status_code == 200


@pytest.mark.parametrize(
    "headers", [{}, {"Origin": EVIL}, {"Origin": "null"}, {"Origin": OURS + ".evil.test"}]
)
def test_the_cookie_changes_nothing_for_another_site(test_client, cookie, headers):
    guilds = AsyncMock()
    override_dependency(get_guild_service, lambda: guilds)
    response = test_client.delete(
        "/guilds/" + "0" * 8 + "-0000-4000-8000-" + "0" * 12, cookies=cookie, headers=headers
    )
    assert response.status_code == 403
    assert not guilds.mock_calls


def test_the_cookie_changes_things_from_our_own_page(test_client, cookie):
    guilds = AsyncMock()
    override_dependency(get_guild_service, lambda: guilds)
    response = test_client.delete(
        "/guilds/" + "0" * 8 + "-0000-4000-8000-" + "0" * 12,
        cookies=cookie,
        headers={"Origin": OURS},
    )
    assert response.status_code == 204
    assert guilds.mock_calls


@pytest.mark.parametrize("path", ["/auth/login", "/auth/refresh", "/auth/logout", "/demo/login"])
@pytest.mark.parametrize(
    "headers",
    [{"Origin": EVIL}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}],
)
def test_another_site_cannot_sign_a_visitor_in_or_out(test_client, path, headers):
    override_dependency(get_auth_service, lambda: AsyncMock())
    override_dependency(get_demo_service, lambda: AsyncMock())
    response = test_client.post(path, data={"username": "a", "password": "b"}, headers=headers)
    assert response.status_code == 403


def test_signing_out_works_after_the_refresh_token_has_gone(monkeypatch, side_effects):
    redis = RevocationList()
    monkeypatch.setattr(realtime_publisher, "redis", redis)

    async def scenario():
        async with world() as w:
            _, session = await signed_in(w)
            access = session.access_token.access_token
            for _ in range(2):
                await w.call(AuthService, "revoke_session", None, access)

    run(scenario())
    assert len(redis.keys) == 1
    # Told once: the second time the session is already on the list
    assert len(side_effects.events) == 1


def test_signing_out_with_an_expired_access_token_does_nothing(side_effects):
    async def scenario():
        async with world() as w:
            old = await create_access_token(
                "u", "a@x.test", "a", timedelta(seconds=-5), session_id="s"
            )
            await w.call(AuthService, "revoke_session", None, old.access_token)

    run(scenario())
    assert not side_effects.events
