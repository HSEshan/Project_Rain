"""Which routes carry which limit, and that the login limits key the way they say.

`test_rate_limit.py` covers the limiter itself. A limit nobody attached does
nothing, and removing one from a route's `dependencies` is a one-line diff that
no other test would notice. The table below lists every limit: login
(address and account), register, refresh, demo login, uploads, PATCH /users/me
and websocket messages, plus the invite-link routes, message writes, and the
social actions that land on someone else: friend requests, guild invites by
username, group-DM create/add, and marking a channel read.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from main import app
from src.auth.schemas import Token
from src.auth.service import IssuedSession, get_auth_service
from src.auth.utils import CurrentUser, get_current_user
from src.core import rate_limit
from src.core.rate_limit import (
    DEMO_IP,
    FRIEND_REQUEST_USER,
    GROUP_DM_USER,
    GUILD_INVITE_USER,
    INVITE_ACCEPT_USER,
    INVITE_LINK_USER,
    INVITE_PREVIEW_IP,
    LOGIN_ACCOUNT,
    LOGIN_ACCOUNT_IP,
    LOGIN_IP,
    MARK_READ_USER,
    MESSAGE_WRITE_USER,
    PROFILE_USER,
    REFRESH_IP,
    REGISTER_IP,
    UPLOAD_IP,
    UPLOAD_USER,
    limit_login_account,
)
from src.friendship.service import get_friendship_service
from src.utils.exceptions import UnauthorizedException
from tests.conftest import override_dependency

EXPECTED = {
    ("POST", "/auth/register"): {REGISTER_IP.name},
    ("POST", "/auth/login"): {LOGIN_IP.name, "login-account"},
    ("POST", "/auth/refresh"): {REFRESH_IP.name},
    ("POST", "/demo/login"): {DEMO_IP.name},
    ("POST", "/guilds/{guild_id}/invite-links"): {INVITE_LINK_USER.name},
    ("GET", "/invites/{code}"): {INVITE_PREVIEW_IP.name},
    ("POST", "/invites/{code}/accept"): {INVITE_ACCEPT_USER.name},
    ("PATCH", "/messages/{message_id}"): {MESSAGE_WRITE_USER.name},
    ("DELETE", "/messages/{message_id}"): {MESSAGE_WRITE_USER.name},
    ("PATCH", "/users/me"): {PROFILE_USER.name},
    ("PUT", "/users/me/avatar"): {UPLOAD_IP.name, UPLOAD_USER.name},
    ("PUT", "/guilds/{guild_id}/icon"): {UPLOAD_IP.name, UPLOAD_USER.name},
    ("POST", "/uploads/attachments"): {UPLOAD_IP.name, UPLOAD_USER.name},
    ("POST", "/friendship/friends/request"): {FRIEND_REQUEST_USER.name},
    ("POST", "/guilds/{guild_id}/invite"): {GUILD_INVITE_USER.name},
    ("POST", "/guilds/{guild_id}/bans"): {GUILD_INVITE_USER.name},
    ("POST", "/channels/group"): {GROUP_DM_USER.name},
    ("POST", "/channels/{channel_id}/members"): {GROUP_DM_USER.name},
    ("POST", "/channels/{channel_id}/read"): {MARK_READ_USER.name},
}


def rules_on(route: APIRoute) -> set[str]:
    """The rule names behind a route's dependencies, read from the closures
    `limit_ip` / `limit_user` return."""
    names = set()
    for dependant in route.dependant.dependencies:
        call = dependant.call
        if call is limit_login_account:
            names.add("login-account")
            continue
        for cell in getattr(call, "__closure__", None) or ():
            value = cell.cell_contents
            if isinstance(value, rate_limit.RateLimit):
                names.add(value.name)
    return names


def routes() -> dict[tuple[str, str], APIRoute]:
    table = {}
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                table[(method, route.path)] = route
    return table


@pytest.mark.parametrize("key", EXPECTED, ids=lambda k: f"{k[0]} {k[1]}")
def test_the_route_carries_its_limit(key):
    table = routes()
    assert key in table, f"{key} is not a route any more; update this table"
    assert rules_on(table[key]) == EXPECTED[key]


def test_every_rule_is_used_somewhere():
    used = set().union(*(rules_on(r) for r in routes().values()))
    defined = {
        value.name for value in vars(rate_limit).values() if isinstance(value, rate_limit.RateLimit)
    }
    # The account-wide login rules are applied inside `limit_login_account`
    defined -= {LOGIN_ACCOUNT.name, LOGIN_ACCOUNT_IP.name}
    assert defined <= used, f"defined but attached to nothing: {defined - used}"


# --------------------------------------------------------------------------
# Login keys, end to end through the route with a counting fake
# --------------------------------------------------------------------------


class CountingRedis:
    def __init__(self):
        self.counts: dict[str, int] = {}

    async def eval(self, script, numkeys, key, window):
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], window]


class WrongPassword:
    async def login_user(self, form):
        raise UnauthorizedException("Incorrect email or password")


class RightPassword:
    async def login_user(self, form):
        from datetime import timedelta

        from libs.db import generate_timestamp

        return IssuedSession(
            access_token=Token(
                access_token="t",
                token_type="bearer",
                user_id="u1",
                username="alice",
                expires_at=4_102_444_800,
            ),
            refresh_token="r",
            refresh_expires_at=generate_timestamp(timedelta(days=1)),
        )


@pytest.fixture()
def limited(monkeypatch):
    redis = CountingRedis()
    monkeypatch.setattr(rate_limit.realtime_publisher, "redis", redis)
    monkeypatch.setattr(rate_limit.settings, "RATE_LIMIT_ENABLED", True)
    return redis


def login(client: TestClient, who: str, ip: str):
    return client.post(
        "/auth/login",
        data={"username": who, "password": "Guess123!"},
        headers={"X-Real-IP": ip},
    )


def test_guessing_one_account_from_one_address_is_cut_off(limited, test_client):
    override_dependency(get_auth_service, lambda: WrongPassword())
    codes = [
        login(test_client, "victim@example.test", "198.51.100.1").status_code
        for _ in range(LOGIN_ACCOUNT_IP.limit + 1)
    ]
    assert codes[:-1] == [401] * LOGIN_ACCOUNT_IP.limit
    assert codes[-1] == 429


def test_the_cutoff_does_not_lock_the_owner_out_from_their_own_address(limited, test_client):
    override_dependency(get_auth_service, lambda: WrongPassword())
    for _ in range(LOGIN_ACCOUNT_IP.limit + 1):
        login(test_client, "victim@example.test", "198.51.100.1")

    override_dependency(get_auth_service, lambda: RightPassword())
    assert login(test_client, "victim@example.test", "203.0.113.9").status_code == 200


def test_the_account_key_ignores_case_and_padding(limited, test_client):
    override_dependency(get_auth_service, lambda: WrongPassword())
    spellings = ["Victim@Example.test", " victim@example.test ", "VICTIM@EXAMPLE.TEST"]
    for i in range(LOGIN_ACCOUNT_IP.limit):
        login(test_client, spellings[i % len(spellings)], "198.51.100.1")
    assert login(test_client, "victim@example.test", "198.51.100.1").status_code == 429


def test_the_account_is_never_stored_in_the_clear(limited, test_client):
    override_dependency(get_auth_service, lambda: WrongPassword())
    login(test_client, "victim@example.test", "198.51.100.1")
    assert limited.counts
    assert not any("victim" in key for key in limited.counts)


# --------------------------------------------------------------------------
# Social actions, keyed on the account
# --------------------------------------------------------------------------


class AcceptsEveryRequest:
    async def create_friend_request(self, user, to_username):
        from libs.db import generate_id, generate_timestamp

        return {
            "id": generate_id(),
            "from_user_id": user.id,
            "to_user_id": generate_id(),
            "status": "pending",
            "created_at": generate_timestamp(),
        }


def signed_in_as(user_id: str):
    override_dependency(
        get_current_user,
        lambda: CurrentUser(email=f"{user_id}@example.test", name=user_id, id=user_id),
    )


def befriend(client: TestClient, ip: str = "198.51.100.1"):
    return client.post(
        "/friendship/friends/request",
        params={"to_username": "victim"},
        headers={"X-Real-IP": ip},
    )


def test_a_friend_request_loop_is_cut_off_per_account(limited, test_client):
    override_dependency(get_friendship_service, lambda: AcceptsEveryRequest())
    signed_in_as("spammer")
    codes = [befriend(test_client).status_code for _ in range(FRIEND_REQUEST_USER.limit + 1)]
    assert codes[:-1] == [201] * FRIEND_REQUEST_USER.limit
    assert codes[-1] == 429
    # A new address does not reset it: the key is the account
    assert befriend(test_client, ip="203.0.113.9").status_code == 429

    # and it is that account's bucket alone
    signed_in_as("someone-else")
    assert befriend(test_client).status_code == 201
