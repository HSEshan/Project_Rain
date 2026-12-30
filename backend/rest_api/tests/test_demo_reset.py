"""Visitor changes must not break the next demo reset."""

from unittest.mock import AsyncMock

import pytest
from libs.db import (
    Channel,
    ChannelMember,
    ChannelType,
    FriendRequest,
    Friendship,
    Guild,
    GuildBan,
    GuildMember,
    Message,
    User,
    generate_timestamp,
)
from sqlalchemy import delete, select
from src.auth.utils import CurrentUser
from src.channel.repository import ChannelRepository
from src.channel.service import ChannelService
from src.demo import seed
from src.demo.data import DEMO, DEMO_GUILD_NAME
from tests.service_db import run, side_effects, world


@pytest.fixture(autouse=True)
def cheap_passwords(monkeypatch):
    monkeypatch.setattr(seed, "get_password_hash", AsyncMock(return_value="unused"))


@pytest.mark.parametrize(
    "change",
    [
        "guild",
        "replacement",
        "channel",
        "wrong_type",
        "request",
        "dm",
        "rename",
        "transfer",
        "delete_guild",
        "delete_channel",
        "ban",
        "kick",
        "accept",
        "decline",
        "group",
        "leave_group",
    ],
)
def test_reset(change, side_effects):
    async def scenario():
        async with world() as w:
            async with w.session() as db, db.begin():
                demo = await seed.reset_demo_state(db)
            guild = await w.scalar(select(Guild))
            friends = await w.scalars(
                select(User).where(User.email.in_([c.email for c in DEMO.companions]))
            )
            friend = friends[0]
            request = await w.scalar(select(FriendRequest))
            requester = await w.scalar(select(User).where(User.id == request.from_user_id))
            channels = await w.guild_channels(guild.id)
            channel = channels[0]
            dm_ids = set(await w.scalars(select(Channel.id).where(Channel.type == ChannelType.DM)))

            if change == "guild":
                await w.guild(demo, DEMO_GUILD_NAME)
            elif change == "dm":
                await w.channel(ChannelType.DM, demo, friend)
            elif change in ("group", "leave_group"):
                group = await w.channel(ChannelType.GROUP_DM, demo, *friends)
                if change == "leave_group":
                    actor = CurrentUser(id=demo.id, name=demo.username, email=demo.email)
                    await w.call(ChannelService, "leave_group_dm", actor, group)
            elif change == "accept":
                await w.friends(demo, requester)
                await w.channel(ChannelType.DM, demo, requester)

            async with w.session() as db, db.begin():
                if change in ("channel", "replacement", "wrong_type", "delete_channel"):
                    if change != "channel":
                        await ChannelRepository.delete_channels(db, [channel.id])
                    if change != "delete_channel":
                        kind = channel.type
                        if change == "wrong_type":
                            kind = (
                                ChannelType.GUILD_VOICE
                                if kind == ChannelType.GUILD_TEXT
                                else ChannelType.GUILD_TEXT
                            )
                        db.add(
                            Channel(
                                guild_id=guild.id,
                                name=channel.name,
                                type=kind,
                                description="visitor",
                            )
                        )
                elif change == "request":
                    db.add(FriendRequest(from_user_id=requester.id, to_user_id=demo.id))
                elif change in ("accept", "decline"):
                    await db.delete(request)
                elif change in ("rename", "transfer"):
                    db.add(guild)
                    if change == "rename":
                        guild.name = "visitor"
                    else:
                        guild.owner_id = friend.id
                elif change == "delete_guild":
                    await ChannelRepository.delete_channels(db, [c.id for c in channels])
                    await db.execute(delete(GuildMember))
                    db.add(guild)
                    guild.deleted_at = generate_timestamp()
                elif change in ("ban", "kick"):
                    await db.delete(await db.get(GuildMember, (guild.id, friend.id)))
                    await db.execute(
                        delete(ChannelMember).where(
                            ChannelMember.user_id == friend.id,
                            ChannelMember.channel_id.in_([c.id for c in channels]),
                        )
                    )
                    if change == "ban":
                        db.add(GuildBan(guild_id=guild.id, user_id=friend.id, banned_by=demo.id))

            async with w.session() as db, db.begin():
                await seed.reset_demo_state(db)
            restored = await w.scalar(select(Guild))
            assert (restored.name, restored.owner_id) == (DEMO_GUILD_NAME, demo.id)
            assert restored.deleted_at is None
            if change == "guild":
                assert restored.id == guild.id
            current = await w.guild_channels(restored.id)
            assert sorted((c.name, c.type.value, c.description) for c in current) == sorted(
                (c.name, c.type.value, c.description) for c in DEMO.channels
            )
            # Unfiltered: nothing deleted is left for the purge either
            assert len(
                await w.scalars(select(Channel.id).where(Channel.guild_id.is_not(None)))
            ) == len(current)
            if change == "channel":
                assert channel.id in {c.id for c in current}
            assert not await w.scalars(select(GuildBan))
            assert set(await w.scalars(select(GuildMember.user_id))) == {
                demo.id,
                *(f.id for f in friends),
            }
            for c in current:
                assert sorted(
                    await w.scalars(
                        select(ChannelMember.user_id).where(ChannelMember.channel_id == c.id)
                    )
                ) == sorted([demo.id, *(f.id for f in friends)])
            memberships = await w.scalars(
                select(ChannelMember.channel_id).where(
                    ChannelMember.user_id == demo.id, ChannelMember.channel_id.in_(dm_ids)
                )
            )
            assert sorted(memberships) == sorted(dm_ids)
            assert (await w.scalar(select(FriendRequest))).from_user_id == requester.id
            assert len(await w.scalars(select(Friendship))) == len(friends)
            assert (
                set(await w.scalars(select(Channel.id).where(Channel.guild_id.is_(None)))) == dm_ids
            )

    run(scenario())


def test_reset_preserves_unseeded_account_on_same_domain():
    async def scenario():
        async with world() as w:
            other = await w.user("other")
            guild_id = await w.guild(other)
            async with w.session() as db, db.begin():
                user = await db.get(User, other.id)
                user.email = "other@rain.demo"
                await db.flush()
                await seed.reset_demo_state(db)
            assert await w.scalar(select(Guild.id).where(Guild.owner_id == other.id)) == guild_id

    run(scenario())


def test_duplicate_created_after_cleanup(monkeypatch):
    async def scenario():
        async with world() as w:
            async with w.session() as db, db.begin():
                await seed.reset_demo_state(db)
            original = seed._seed_messages
            name = next(iter(DEMO.guild_messages))
            channel = await w.scalar(select(Channel).where(Channel.name == name))

            async def insert_before_messages(db, *args):
                db.add(Channel(guild_id=channel.guild_id, name=name, type=channel.type))
                await db.flush()
                await original(db, *args)

            monkeypatch.setattr(seed, "_seed_messages", insert_before_messages)
            async with w.session() as db, db.begin():
                await seed.reset_demo_state(db)
            messages = await w.scalars(select(Message).where(Message.channel_id == channel.id))
            assert len(messages) == len(DEMO.guild_messages[name])

    run(scenario())
