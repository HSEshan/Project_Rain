"""A malformed id is a 422 at the edge, not a 500 from Postgres (authz review
2026-12-09, L6), and the bulk endpoints refuse an unbounded list.

The services are replaced by a stub that fails the test if reached: a 422 must
come from parameter validation, before any query could run.
"""

from unittest.mock import AsyncMock

import pytest
from src.auth.utils import CurrentUser, get_current_user
from src.channel.service import get_channel_service
from src.friendship.service import get_friendship_service
from src.guild.service import get_guild_service
from src.message.service import get_message_service
from src.user.service import get_user_service
from src.utils.ids import MAX_BULK_IDS
from src.voice.service import get_voice_service
from tests.conftest import override_dependency

GOOD = "00000000-0000-4000-8000-000000000000"


class Unreachable:
    def __getattr__(self, name):
        raise AssertionError(f"service reached with a malformed id ({name})")


@pytest.fixture()
def client(test_client):
    override_dependency(
        get_current_user, lambda: CurrentUser(email="a@example.com", name="a", id=GOOD)
    )
    for dependency in (
        get_channel_service,
        get_friendship_service,
        get_guild_service,
        get_message_service,
        get_user_service,
        get_voice_service,
    ):
        override_dependency(dependency, Unreachable)
    return test_client


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/guilds/not-a-uuid"),
        ("delete", "/api/guilds/not-a-uuid"),
        ("post", f"/api/guilds/{GOOD}/bans/not-a-uuid"),
        ("delete", f"/api/guilds/{GOOD}/bans/1"),
        ("get", "/api/channels/not-a-uuid"),
        ("delete", "/api/messages/not-a-uuid"),
        ("get", "/api/users/not-a-uuid/profile"),
        ("get", "/api/users/?user_id=not-a-uuid"),
        ("post", "/api/channels/not-a-uuid/voice/join"),
    ],
)
def test_a_malformed_id_is_a_422(client, method, path):
    response = getattr(client, method)(path)
    assert response.status_code == 422, (path, response.status_code, response.text)


def test_bulk_users_refuses_too_many_ids_and_non_ids(client):
    too_many = {"ids": [GOOD] * (MAX_BULK_IDS + 1)}
    assert client.post("/api/users/bulk", json=too_many).status_code == 422
    assert client.post("/api/users/bulk", json={"ids": ["x"]}).status_code == 422


@pytest.mark.parametrize("path, body", [
    ("dm", {"user_id": GOOD, "user_id2": "bad"}),
    ("dm", {"user_id": "bad", "user_id2": GOOD}),
    ("group", {"user_ids": [GOOD, "bad"]}),
    (f"{GOOD}/members", {"user_id": "bad"}),
])
def test_dm_member_ids_are_validated(client, path, body):
    assert client.post(f"/api/channels/{path}", json=body).status_code == 422


def test_group_rejects_the_same_member_in_two_cases(client):
    member = "abcdefab-0000-4000-8000-000000000000"
    body = {"user_ids": [member, member.upper()]}
    assert client.post("/api/channels/group", json=body).status_code == 422


def test_delete_uses_the_same_message_id_as_history(client):
    service = AsyncMock()
    override_dependency(get_message_service, lambda: service)
    message_id = "abcdefab-0000-4000-8000-000000000000"
    assert client.delete(f"/api/messages/{message_id.upper()}").status_code == 204
    assert service.delete_message.await_args.args[1] == message_id


def test_bulk_participants_refuses_too_many_ids_and_non_ids(client):
    too_many = [GOOD] * (MAX_BULK_IDS + 1)
    assert client.post("/api/channels/bulk/participants", json=too_many).status_code == 422
    assert client.post("/api/channels/bulk/participants", json=["x"]).status_code == 422


def test_an_id_reaches_the_service_in_lower_case(test_client):
    """Postgres matches a UUID in any case, but LiveKit rooms, Redis keys and
    comparisons in Python do not. Leaving a group by an upper-case id left the
    group and stayed connected to its call."""
    seen = []

    class Recording:
        async def leave_group_dm(self, user, channel_id):
            seen.append(channel_id)

        async def remove_guild_member(self, *, user, guild_id, member_id):
            seen.extend([guild_id, member_id])

    mixed = "ABCDEF00-0000-4000-8000-00000000000A"
    override_dependency(
        get_current_user, lambda: CurrentUser(email="a@example.com", name="a", id=GOOD)
    )
    override_dependency(get_channel_service, Recording)
    override_dependency(get_guild_service, Recording)

    test_client.delete(f"/api/channels/{mixed}/members/me")
    test_client.delete(f"/api/guilds/{mixed}/members/{mixed}")
    assert seen == [mixed.lower()] * 3
