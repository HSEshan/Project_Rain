"""Record the PostgreSQL form of statements SQLite actually executes."""

import pytest
from libs.db import Channel, ChannelType, Guild, GuildMember, GuildMemberRole
from sqlalchemy import event, select, update
from sqlalchemy.dialects import postgresql
from src.channel.schemas import GroupDMMemberAdd, GuildChannelCreate
from src.channel.service import ChannelService
from src.guild.invite_links import InviteLinkService
from src.guild.schemas import GuildUpdate, InviteLinkCreate
from src.guild.service import GuildService
from src.utils.exceptions import NotFoundException
from tests.service_db import run, side_effects, world


@pytest.mark.parametrize(
    "method",
    [
        "transfer_ownership",
        "leave_guild",
        "create_guild_channel",
        "delete_guild",
        "delete_guild_channel",
        "join_guild",
        "leave_group_dm",
        "add_group_dm_member",
        "create_link",
        "update_guild",
        "update_member_role",
        "remove_ban",
        "revoke_link",
    ],
)
def test_parent_first(method, side_effects):
    async def scenario():
        async with world() as w:
            a, b, c, d = [await w.user(name) for name in ("alice", "bob", "cara", "dan")]
            guild = await w.guild(a)
            await w.member(guild, b)
            channel = str((await w.guild_channels(guild))[0].id)
            group = await w.channel(ChannelType.GROUP_DM, a, b)
            await w.friends(a, c)
            await w.call(GuildService, "remove_guild_member", a, guild, c.id, ban=True)
            link = await w.call(InviteLinkService, "create_link", a, guild, InviteLinkCreate())
            calls = {
                "transfer_ownership": (GuildService, a, guild, b.id),
                "leave_guild": (GuildService, b, guild),
                "create_guild_channel": (
                    ChannelService,
                    a,
                    guild,
                    GuildChannelCreate(name="new", type=ChannelType.GUILD_TEXT),
                ),
                "delete_guild": (GuildService, a, guild),
                "delete_guild_channel": (ChannelService, a, channel),
                "leave_group_dm": (ChannelService, a, group),
                "add_group_dm_member": (ChannelService, a, group, GroupDMMemberAdd(user_id=c.id)),
                "create_link": (InviteLinkService, a, guild, InviteLinkCreate()),
                "update_guild": (GuildService, a, guild, GuildUpdate(name="New")),
                "update_member_role": (GuildService, a, guild, b.id, GuildMemberRole.MODERATOR),
                "remove_ban": (GuildService, a, guild, c.id),
                "revoke_link": (InviteLinkService, a, guild, link.code),
            }
            sql = []

            @event.listens_for(w.engine.sync_engine, "before_execute")
            def record(conn, clause, *args):
                sql.append(str(clause.compile(dialect=postgresql.dialect())))

            if method == "join_guild":
                await w.member(guild, d)
            else:
                service, *args = calls[method]
                await w.call(service, method, *args)

            if method == "delete_guild_channel":
                assert "FOR " not in sql.pop(0)  # Resolve the guild id only.
            parent = "channels" if "group_dm" in method else "guilds"
            assert f"FROM {parent}" in sql[0] and sql[0].endswith("FOR NO KEY UPDATE")
            if method.startswith("delete"):
                lock = next(i for i, s in enumerate(sql) if "FROM channels" in s and "FOR " in s)
                assert lock < next(i for i, s in enumerate(sql) if s.startswith("DELETE"))

    run(scenario())


def test_transfer_refreshes_cached_rows(side_effects):
    async def scenario():
        async with world() as w:
            a, b = await w.user("alice"), await w.user("bob")
            gid = await w.guild(a)
            await w.member(gid, b, GuildMemberRole.ADMIN)
            async with w.session() as db:
                async with db.begin():
                    guild = await db.get(Guild, gid)
                    member = await db.get(GuildMember, (gid, b.id))
                async with w.session() as other, other.begin():
                    await other.execute(update(Guild).values(name="renamed"))
                    await other.execute(
                        update(GuildMember)
                        .where(GuildMember.user_id == b.id)
                        .values(role=GuildMemberRole.MEMBER)
                    )
                await GuildService(db).transfer_ownership(a, gid, b.id)
                assert guild.name == "renamed"
                await db.refresh(member)
                assert member.role == GuildMemberRole.ADMIN

    run(scenario())


def test_leave_refreshes_cached_group_owner(side_effects):
    async def scenario():
        async with world() as w:
            a, b = await w.user("alice"), await w.user("bob")
            group = await w.channel(ChannelType.GROUP_DM, a, b)
            async with w.session() as db:
                async with db.begin():
                    cached = await db.get(Channel, group)
                async with w.session() as other, other.begin():
                    await other.execute(update(Channel).values(owner_id=b.id))
                await ChannelService(db).leave_group_dm(b, group)
                assert cached.owner_id == a.id
                assert await w.scalar(select(Channel.owner_id)) == a.id

    run(scenario())


def test_missing_parents_keep_membership_errors(side_effects):
    async def scenario():
        async with world() as w:
            a = await w.user("alice")
            group = await w.channel(ChannelType.GROUP_DM, a)
            await w.call(ChannelService, "leave_group_dm", a, group)
            with pytest.raises(NotFoundException, match="not a member of this channel"):
                await w.call(ChannelService, "leave_group_dm", a, group)
            gid = await w.guild(a)
            await w.call(GuildService, "delete_guild", a, gid)
            with pytest.raises(NotFoundException, match="not a member of this guild"):
                await w.call(GuildService, "leave_guild", a, gid)

    run(scenario())
