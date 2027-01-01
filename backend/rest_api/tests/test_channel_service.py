"""Who may see, create, join and leave channels.

Group DMs have no roles, so their one safety rule is "you can only add your own
friends". Guild channels go through the guild policy. Reads of a channel are for
its members, and a bulk read leaves out what is not yours rather than refusing.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from libs.db import (
    MAX_GROUP_DM_MEMBERS,
    Channel,
    ChannelMember,
    ChannelType,
    GuildMemberRole,
    Message,
    generate_id,
)
from pydantic import ValidationError
from sqlalchemy import select, update
from src.channel.schemas import (
    GroupDMCreate,
    GroupDMMemberAdd,
    GroupDMUpdate,
    GuildChannelCreate,
)
from src.channel.service import ChannelService
from src.utils.exceptions import (
    AlreadyExistsException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from tests.service_db import run, side_effects, world


async def members_of(w, channel_id) -> set[str]:
    rows = await w.scalars(
        select(ChannelMember.user_id).where(ChannelMember.channel_id == channel_id)
    )
    return {str(r) for r in rows}


async def owner_of(w, channel_id):
    value = await w.scalar(select(Channel.owner_id).where(Channel.id == channel_id))
    return str(value) if value else None


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------


def test_a_channel_is_visible_to_its_members_only(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            dm = await w.channel(ChannelType.DM, a, b)
            with pytest.raises(NotFoundException):
                await w.call(ChannelService, "get_channel_by_id", c, dm)
            with pytest.raises(NotFoundException):
                await w.call(ChannelService, "get_channel_members", c, dm)
            channel = await w.call(ChannelService, "get_channel_by_id", b, dm)
            assert str(channel.id) == dm

    run(scenario())


def test_channels_are_listed_oldest_first(side_effects):
    async def scenario():
        async with world() as w:
            a, *others = [await w.user(n) for n in "abcdefg"]
            made = [await w.channel(ChannelType.DM, a, other) for other in others]
            async with w.session() as db:
                for age, channel_id in enumerate(made):
                    await db.execute(
                        update(Channel)
                        .where(Channel.id == channel_id)
                        .values(created_at=datetime.now(UTC) - timedelta(days=age))
                    )
                await db.commit()
            listed = await w.call(ChannelService, "get_user_channels", a)
            assert [str(channel.id) for channel in listed] == made[::-1]

    run(scenario())


def test_bulk_participants_leaves_out_channels_you_are_not_in(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c, d = [await w.user(n) for n in "abcd"]
            mine = await w.channel(ChannelType.DM, a, b)
            theirs = await w.channel(ChannelType.DM, c, d)
            result = await w.call(ChannelService, "get_channel_participants", a, [mine, theirs])
            result = {str(k): [str(u) for u in v] for k, v in result.items()}
            assert result == {mine: [b.id]}

    run(scenario())


# --------------------------------------------------------------------------
# Direct messages
# --------------------------------------------------------------------------


def test_there_is_no_route_to_open_a_dm():
    # DMs are made by accepting a friend request, once per pair. A route that
    # made another on every call littered both sidebars with duplicates and told
    # neither side, so it was removed.
    from fastapi.routing import APIRoute
    from main import app

    paths = {r.path for r in app.routes if isinstance(r, APIRoute)}
    assert "/channels/dm" not in paths
    assert not hasattr(ChannelService, "create_dm_channel")


# --------------------------------------------------------------------------
# Group DMs
# --------------------------------------------------------------------------


async def friends_of(w, me, *names):
    people = [await w.user(n) for n in names]
    for person in people:
        await w.friends(me, person)
    return people


def test_a_group_can_only_be_made_of_your_friends(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            f1, f2 = await friends_of(w, me, "f1", "f2")
            stranger = await w.user("stranger")
            with pytest.raises(ForbiddenException):
                await w.call(
                    ChannelService,
                    "create_group_dm",
                    me,
                    GroupDMCreate(user_ids=[f1.id, stranger.id]),
                )
            assert await w.scalars(select(Channel.id)) == []

            channel = await w.call(
                ChannelService, "create_group_dm", me, GroupDMCreate(user_ids=[f1.id, f2.id])
            )
            assert await members_of(w, channel.id) == {me.id, f1.id, f2.id}
            assert str(channel.owner_id) == me.id

    run(scenario())


def test_the_creator_cannot_list_themselves_and_duplicates_are_refused(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            (f1,) = await friends_of(w, me, "f1")
            with pytest.raises(BadRequestException):
                await w.call(
                    ChannelService, "create_group_dm", me, GroupDMCreate(user_ids=[f1.id, me.id])
                )
            with pytest.raises(ValueError):
                GroupDMCreate(user_ids=[f1.id, f1.id])
            with pytest.raises(ValueError):
                GroupDMCreate(user_ids=[f1.id])  # that is a DM
            with pytest.raises(ValueError):
                GroupDMCreate(user_ids=[generate_id() for _ in range(MAX_GROUP_DM_MEMBERS)])

    run(scenario())


def test_adding_needs_membership_and_friendship(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            f1, f2, f3 = await friends_of(w, me, "f1", "f2", "f3")
            group = await w.channel(ChannelType.GROUP_DM, me, f1, f2)
            stranger = await w.user("stranger")

            # f1 is in the group but is not friends with f3
            with pytest.raises(ForbiddenException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    f1,
                    group,
                    GroupDMMemberAdd(user_id=f3.id),
                )
            # f3 is not in the group at all
            with pytest.raises(NotFoundException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    f3,
                    group,
                    GroupDMMemberAdd(user_id=f3.id),
                )
            with pytest.raises(ForbiddenException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    me,
                    group,
                    GroupDMMemberAdd(user_id=stranger.id),
                )
            with pytest.raises(AlreadyExistsException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    me,
                    group,
                    GroupDMMemberAdd(user_id=f1.id),
                )

            roster = await w.call(
                ChannelService, "add_group_dm_member", me, group, GroupDMMemberAdd(user_id=f3.id)
            )
            assert {m.user_id for m in roster.members} == {me.id, f1.id, f2.id, f3.id}
            assert f3.id in side_effects.invalidated

    run(scenario())


def test_a_group_is_capped(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            friends = await friends_of(w, me, *[f"f{i}" for i in range(MAX_GROUP_DM_MEMBERS)])
            group = await w.channel(ChannelType.GROUP_DM, me, *friends[: MAX_GROUP_DM_MEMBERS - 1])
            with pytest.raises(BadRequestException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    me,
                    group,
                    GroupDMMemberAdd(user_id=friends[-1].id),
                )
            assert len(await members_of(w, group)) == MAX_GROUP_DM_MEMBERS

    run(scenario())


def test_group_operations_refuse_other_channel_kinds(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            (f1,) = await friends_of(w, me, "f1")
            dm = await w.channel(ChannelType.DM, me, f1)
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "update_group_dm", me, dm, GroupDMUpdate(name="x"))
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "leave_group_dm", me, dm)
            assert await members_of(w, dm) == {me.id, f1.id}

    run(scenario())


def test_any_member_renames_and_a_stranger_cannot(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c, out = [await w.user(n) for n in ("a", "b", "c", "out")]
            group = await w.channel(ChannelType.GROUP_DM, a, b, c)
            with pytest.raises(NotFoundException):
                await w.call(
                    ChannelService, "update_group_dm", out, group, GroupDMUpdate(name="mine")
                )
            channel = await w.call(
                ChannelService, "update_group_dm", c, group, GroupDMUpdate(name="  Trip  ")
            )
            assert channel.name == "Trip"
            channel = await w.call(
                ChannelService, "update_group_dm", b, group, GroupDMUpdate(name="   ")
            )
            assert channel.name is None

    run(scenario())


def test_the_owner_leaving_hands_the_room_to_the_longest_standing_member(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            group = await w.channel(ChannelType.GROUP_DM, a, b, c)
            # Separate inserts can share a clock tick. Give b a clear head start.
            async with w.sessions.begin() as db:
                await db.execute(
                    update(ChannelMember)
                    .where(ChannelMember.channel_id == group, ChannelMember.user_id == b.id)
                    .values(joined_at=datetime(2000, 1, 1, tzinfo=UTC))
                )
            await w.call(ChannelService, "leave_group_dm", a, group)
            assert await owner_of(w, group) == b.id
            assert await members_of(w, group) == {b.id, c.id}
            assert side_effects.removed_from_rooms == [([group], a.id)]

            # A non-owner leaving changes nothing about ownership
            await w.call(ChannelService, "leave_group_dm", c, group)
            assert await owner_of(w, group) == b.id

    run(scenario())


def test_the_last_one_out_leaves_the_channel_to_the_purge(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            group = await w.channel(ChannelType.GROUP_DM, a, b, c)
            async with w.session() as db:
                db.add(Message(content="hi", sender_id=a.id, channel_id=group, seq=1, change_seq=1))
                await db.commit()
            for person in (a, b, c):
                await w.call(ChannelService, "leave_group_dm", person, group)
            assert await w.scalar(select(Channel.deleted_at).where(Channel.id == group))

    run(scenario())


# --------------------------------------------------------------------------
# Guild channels
# --------------------------------------------------------------------------


async def a_guild(w):
    owner, admin, mem, out = [await w.user(n) for n in ("owner", "admin", "mem", "out")]
    guild_id = await w.guild(owner)
    await w.member(guild_id, admin, GuildMemberRole.ADMIN)
    await w.member(guild_id, mem)
    return guild_id, {"owner": owner, "admin": admin, "mem": mem, "out": out}


NEW = GuildChannelCreate(type=ChannelType.GUILD_TEXT, name="new")


def test_creating_a_guild_channel_is_for_admins(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "create_guild_channel", p["mem"], guild_id, NEW)
            with pytest.raises(NotFoundException):
                await w.call(ChannelService, "create_guild_channel", p["out"], guild_id, NEW)
            channel = await w.call(
                ChannelService, "create_guild_channel", p["admin"], guild_id, NEW
            )
            # Every member of the guild is in the new channel, and nobody else
            assert await members_of(w, channel.id) == {p["owner"].id, p["admin"].id, p["mem"].id}

    run(scenario())


def test_deleting_a_guild_channel_is_for_admins_and_never_a_dm(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            channel = await w.call(
                ChannelService, "create_guild_channel", p["admin"], guild_id, NEW
            )
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "delete_guild_channel", p["mem"], str(channel.id))
            with pytest.raises(NotFoundException):
                await w.call(ChannelService, "delete_guild_channel", p["out"], str(channel.id))
            await w.call(ChannelService, "delete_guild_channel", p["admin"], str(channel.id))
            assert await members_of(w, channel.id) == set()
            assert channel.id not in [c.id for c in await w.guild_channels(guild_id)]
            assert side_effects.closed_rooms == [str(channel.id)]

            dm = await w.channel(ChannelType.DM, p["mem"], p["out"])
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "delete_guild_channel", p["mem"], dm)

    run(scenario())


def test_deleting_does_not_tell_an_outsider_which_channels_exist(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            guild_channel = str((await w.guild_channels(guild_id))[0].id)
            dm = await w.channel(ChannelType.DM, p["owner"], p["mem"])
            answers = set()
            for channel_id in (generate_id(), dm, guild_channel):
                with pytest.raises(HTTPException) as refusal:
                    await w.call(ChannelService, "delete_guild_channel", p["out"], channel_id)
                answers.add((refusal.value.status_code, refusal.value.detail))
            assert answers == {(404, "You are not a member of this channel")}

    run(scenario())


@pytest.mark.parametrize("kind", [ChannelType.DM, ChannelType.GROUP_DM, "dm", "group_dm"])
def test_a_guild_channel_cannot_have_a_dm_type(kind):
    """A guild channel typed group_dm was manageable through
    the group-DM routes, which know nothing about guild permissions."""
    with pytest.raises(ValidationError):
        GuildChannelCreate(type=kind, name="sneaky")


@pytest.mark.parametrize("kind", ["guild_text", "guild_voice"])
def test_guild_text_and_voice_are_accepted(kind):
    assert GuildChannelCreate(type=kind, name="fine").type == ChannelType(kind)


def test_a_guild_channel_typed_group_dm_is_not_a_group_dm(side_effects):
    """A row created before the schema refused the type stays out of reach of
    the group-DM routes: no adding outsiders, no renaming, no leaving."""

    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            (friend,) = await friends_of(w, p["mem"], "friend")
            legacy = await w.channel(
                ChannelType.GROUP_DM, p["owner"], p["admin"], p["mem"], guild_id=guild_id
            )
            with pytest.raises(ForbiddenException):
                await w.call(
                    ChannelService,
                    "add_group_dm_member",
                    p["mem"],
                    legacy,
                    GroupDMMemberAdd(user_id=friend.id),
                )
            with pytest.raises(ForbiddenException):
                await w.call(
                    ChannelService, "update_group_dm", p["mem"], legacy, GroupDMUpdate(name="mine")
                )
            with pytest.raises(ForbiddenException):
                await w.call(ChannelService, "leave_group_dm", p["mem"], legacy)
            assert await members_of(w, legacy) == {p["owner"].id, p["admin"].id, p["mem"].id}

    run(scenario())


def test_a_read_mark_past_the_bigint_range_is_refused():
    """Past int64 the driver refused the bind, a 500 instead of a 422."""
    from pydantic import ValidationError
    from src.channel.schemas import MarkRead

    assert MarkRead(seq=2**63 - 1).seq == 2**63 - 1
    with pytest.raises(ValidationError):
        MarkRead(seq=2**63)
    with pytest.raises(ValidationError):
        MarkRead(seq=99999999999999999999)
