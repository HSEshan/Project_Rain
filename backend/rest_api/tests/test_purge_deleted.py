"""Deleted guilds and channels: gone for everyone at once, removed a week later."""

from datetime import timedelta

import pytest
from libs.db import (
    Attachment,
    Channel,
    ChannelMember,
    ChannelType,
    Guild,
    GuildAuditEntry,
    GuildInvite,
    GuildInviteLink,
    GuildMember,
    Message,
    generate_timestamp,
)
from sqlalchemy import select, update
from src.channel import purge
from src.channel.service import ChannelService
from src.guild.invite_links import InviteLinkService
from src.guild.repository import GuildRepository
from src.guild.schemas import InviteLinkCreate
from src.guild.service import GuildService
from src.message.service import MessageService
from src.utils.exceptions import NotFoundException
from tests.service_db import run, side_effects, world


@pytest.fixture(autouse=True)
def purging(monkeypatch, side_effects):
    monkeypatch.setattr(purge.settings, "PURGE_DELETED", True)
    monkeypatch.setattr(purge, "PURGE_BATCH", 2)
    monkeypatch.setattr(purge, "delete_quietly", side_effects.delete_quietly)
    return side_effects


async def a_guild(w):
    """A guild with an icon, a member, a link, an audit entry, and five
    messages, one with an image."""
    owner, member = await w.user("owner"), await w.user("member")
    guild_id = await w.guild(owner)
    await w.member(guild_id, member)
    channel_id = next(
        str(c.id) for c in await w.guild_channels(guild_id) if c.type == ChannelType.GUILD_TEXT
    )
    async with w.session() as db, db.begin():
        await db.execute(update(Guild).values(icon_key="icons/one.webp"))
        db.add(GuildAuditEntry(guild_id=guild_id, actor_id=owner.id, action="guild_renamed"))
        messages = [
            Message(content="hi", sender_id=owner.id, channel_id=channel_id, seq=n, change_seq=n)
            for n in range(1, 6)
        ]
        db.add_all(messages)
        await db.flush()
        db.add(
            Attachment(
                uploader_id=owner.id,
                message_id=messages[0].id,
                key="attachments/one.webp",
                content_type="image/webp",
                size_bytes=1,
                width=1,
                height=1,
            )
        )
    return guild_id, channel_id, owner, member


async def a_week_later(w):
    async with w.session() as db, db.begin():
        for model in (Guild, Channel):
            await db.execute(
                update(model)
                .where(model.deleted_at.is_not(None))
                .values(
                    deleted_at=generate_timestamp(-purge.DELETED_RETENTION - timedelta(minutes=1))
                )
            )


def test_a_deleted_guild_is_out_of_reach_and_its_messages_wait():
    async def scenario():
        async with world() as w:
            guild_id, channel_id, owner, member = await a_guild(w)
            link = await w.call(
                InviteLinkService, "create_link", owner, guild_id, InviteLinkCreate()
            )
            outsider = await w.user("outsider")
            await w.call(GuildService, "create_guild_invite", owner, guild_id, outsider.id)
            await w.call(GuildService, "delete_guild", owner, guild_id)

            for person in (owner, member):
                assert await w.call(GuildService, "get_user_guilds", person) == []
                with pytest.raises(NotFoundException):
                    await w.call(MessageService, "get_message_page", person, channel_id)
            for model in (GuildInvite, GuildInviteLink, GuildMember, ChannelMember):
                assert await w.scalars(select(model)) == []
            with pytest.raises(NotFoundException):
                await w.call(InviteLinkService, "accept", outsider, link.code)
            # Even an invite that somehow survived leads nowhere
            async with w.session() as db:
                with pytest.raises(NotFoundException):
                    await GuildRepository.join_guild(db, guild_id, outsider.id)

            assert len(await w.scalars(select(Message.id))) == 5
            assert await purge.purge_deleted(w.sessions) == 0
            assert len(await w.scalars(select(Message.id))) == 5

    run(scenario())


def test_a_new_member_does_not_join_a_deleted_channel():
    async def scenario():
        async with world() as w:
            guild_id, channel_id, owner, _ = await a_guild(w)
            await w.call(ChannelService, "delete_guild_channel", owner, channel_id)
            late = await w.user("late")
            await w.member(guild_id, late)
            joined = await w.scalars(
                select(ChannelMember.channel_id).where(ChannelMember.user_id == late.id)
            )
            assert joined and channel_id not in map(str, joined)
            with pytest.raises(NotFoundException, match="not a member of this channel"):
                await w.call(ChannelService, "delete_guild_channel", owner, channel_id)

    run(scenario())


def test_after_a_week_everything_goes(purging):
    async def scenario():
        async with world() as w:
            guild_id, _, owner, member = await a_guild(w)
            await w.friends(owner, member)
            kept_guild = await w.guild(owner, "Kept")
            await w.call(GuildService, "delete_guild", owner, guild_id)
            assert purging.deleted_keys == []
            await a_week_later(w)

            assert await purge.purge_deleted(w.sessions) == 3  # two channels, one guild
            assert await w.scalars(select(Message.id)) == []
            assert await w.scalars(select(GuildAuditEntry.id)) == []
            assert [str(i) for i in await w.scalars(select(Guild.id))] == [kept_guild]
            assert len(await w.scalars(select(Channel.id))) == 2
            assert purging.deleted_keys == ["icons/one.webp"]
            # Left to the media sweep, which takes images no message claims
            assert (await w.scalar(select(Attachment))).message_id is None
            assert await purge.purge_deleted(w.sessions) == 0

    run(scenario())


def test_a_deleted_channel_goes_without_its_guild():
    async def scenario():
        async with world() as w:
            guild_id, channel_id, owner, _ = await a_guild(w)
            await w.call(ChannelService, "delete_guild_channel", owner, channel_id)
            await a_week_later(w)
            assert await purge.purge_deleted(w.sessions) == 1
            assert await w.scalars(select(Message.id)) == []
            assert len(await w.call(GuildService, "get_user_guilds", owner)) == 1

    run(scenario())


def test_a_live_guild_with_no_channels_left_stays():
    async def scenario():
        async with world() as w:
            guild_id, _, owner, _ = await a_guild(w)
            for channel in await w.guild_channels(guild_id):
                await w.call(ChannelService, "delete_guild_channel", owner, str(channel.id))
            await a_week_later(w)
            assert await purge.purge_deleted(w.sessions) == 2
            assert len(await w.call(GuildService, "get_user_guilds", owner)) == 1

    run(scenario())


def test_nothing_is_purged_unless_switched_on(monkeypatch):
    monkeypatch.setattr(purge.settings, "PURGE_DELETED", False)

    async def scenario():
        async with world() as w:
            guild_id, _, owner, _ = await a_guild(w)
            await w.call(GuildService, "delete_guild", owner, guild_id)
            await a_week_later(w)
            assert await purge.purge_deleted(w.sessions) == 0
            assert len(await w.scalars(select(Message.id))) == 5

    run(scenario())
