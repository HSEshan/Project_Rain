"""Measure requests in fresh sessions, excluding fixture SQL."""

import pytest
from libs.db import Channel, ChannelType, Friendship, User
from sqlalchemy import event, or_, select
from src.channel.schemas import GroupDMCreate
from src.channel.service import ChannelService
from src.friendship.service import FriendshipService
from src.guild.service import GuildService
from src.message.service import MessageService
from src.user.schemas import BulkUserRequest, UserResponse
from src.user.service import UserService
from src.utils.exceptions import ForbiddenException
from tests.service_db import run, side_effects, world  # noqa: F401
from tests.test_message_service import post


def capture(w):
    statements = []

    @event.listens_for(w.engine.sync_engine, "before_cursor_execute")
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    return statements


@pytest.mark.parametrize("allowed", [True, False])
def test_group_friend_checks(allowed, side_effects):
    async def check():
        counts = []
        for size in (2, 8):
            async with world() as w:
                me = await w.user("me")
                ids = []
                for i in range(size):
                    friend = await w.user(f"friend{i}")
                    if allowed or i < size - 1:
                        await w.friends(me, friend)
                    ids.append(friend.id)
                statements = capture(w)
                request = GroupDMCreate(user_ids=ids)
                if allowed:
                    await w.call(ChannelService, "create_group_dm", me, request)
                    # SQLite emits separate membership INSERTs. Count reads only.
                    counts.append(sum(sql.startswith("SELECT") for sql in statements))
                    assert side_effects.invalidated[-size - 1:] == [me.id, *ids]
                else:
                    with pytest.raises(ForbiddenException):
                        await w.call(ChannelService, "create_group_dm", me, request)
                    counts.append(len(statements))
        assert counts == ([2, 2] if allowed else [1, 1])

    run(check())


@pytest.mark.parametrize("path", ["friends", "bulk", "channels", "participants", "channel", "guild"])
def test_directory_reads(path):
    async def check():
        samples = []
        for size in (2, 8):
            async with world() as w:
                me = await w.user("me")
                ids, channels = [], []
                for i in range(size):
                    friend = await w.user(f"friend{i}")
                    await w.friends(me, friend)
                    ids.append(friend.id)
                    channels.append(await w.channel(ChannelType.DM, me, friend))
                    if path == "guild":
                        guild_id = await w.guild(me, f"guild{i}")

                # Compare with the original unordered reads on this same database.
                if path == "friends":
                    expected = await w.scalars(
                        select(User)
                        .join(Friendship, or_(
                            Friendship.user_1_id == User.id, Friendship.user_2_id == User.id
                        ))
                        .where(or_(
                            Friendship.user_1_id == me.id, Friendship.user_2_id == me.id
                        ), User.id != me.id)
                    )
                elif path == "bulk":
                    expected = await w.scalars(select(User).where(User.id.in_(ids)))
                elif path == "channels":
                    expected = await w.scalars(select(Channel).where(Channel.id.in_(channels)))

                samples.append(capture(w))
                if path == "friends":
                    rows = await w.call(FriendshipService, "get_user_friends", me.id)
                    assert [UserResponse.model_validate(row).id for row in rows] == [
                        row.id for row in expected
                    ]
                elif path == "bulk":
                    request = BulkUserRequest(ids=ids)
                    result = await w.call(UserService, "get_users_by_ids", request)
                    assert [row.id for row in result.users] == [row.id for row in expected]
                elif path == "channels":
                    rows = await w.call(ChannelService, "get_user_channels", me)
                    assert [row.id for row in rows] == [row.id for row in expected]
                elif path == "channel":
                    row = await w.call(ChannelService, "get_channel_by_id", me, channels[0])
                    assert row.id == channels[0]
                elif path == "guild":
                    row = await w.call(GuildService, "get_guild_for_user", me, guild_id)
                    assert row.id == guild_id
                else:
                    result = await w.call(ChannelService, "get_channel_participants", me, channels)
                    assert result == {channel: [uid] for channel, uid in zip(channels, ids)}

        assert [len(sample) for sample in samples] == [1, 1]
        for (sql,) in samples:
            if path in ("friends", "bulk"):
                assert "password_hash" not in sql and "email" not in sql
            elif path == "participants":
                assert "last_read_seq" not in sql

    run(check())


@pytest.mark.parametrize("changes", [True, False])
def test_message_images(changes):
    async def check():
        samples = []
        for size in (2, 8):
            async with world() as w:
                me = await w.user("me")
                channel = await w.channel(ChannelType.DM, me, await w.user("other"))
                ids = [await post(w, channel, me, image_key=f"{i}.webp") for i in range(size)]
                samples.append(capture(w))
                if changes:
                    feed = await w.call(MessageService, "get_changes", me, channel, 0)
                    rows = feed.changes
                else:
                    page = await w.call(MessageService, "get_message_page", me, channel)
                    rows = page.messages
                assert [row.id for row in rows] == ids
                assert [row.attachments[0].url for row in rows] == [
                    f"/media/{i}.webp" for i in range(size)
                ]
        assert [len(sample) for sample in samples] == ([5, 5] if changes else [4, 4])
        for sample in samples:
            assert "attachments.uploader_id" not in " ".join(sample)

    run(check())


@pytest.mark.parametrize("profile", [True, False])
def test_public_user(profile):
    async def check():
        samples = []
        for size in (2, 8):
            async with world() as w:
                me = await w.user("me")
                for i in range(size):
                    other = await w.user(f"other{i}")
                    await w.friends(me, other)
                samples.append(capture(w))
                if profile:
                    result = await w.call(UserService, "get_profile", me.id, other.id)
                else:
                    user = await w.call(UserService, "get_user_by_id", other.id)
                    result = UserResponse.model_validate(user)
                assert result.id == other.id
        assert [len(sample) for sample in samples] == ([4, 4] if profile else [1, 1])
        for sample in samples:
            sql = " ".join(sample)
            assert "password_hash" not in sql and "users.email" not in sql
            assert "friendships.created_at" not in sql

    run(check())
