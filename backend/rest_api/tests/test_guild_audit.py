"""The audit log records each change once, in the change's own transaction."""

from datetime import timedelta

import pytest
from libs.db import (
    Channel,
    ChannelType,
    GuildAuditEntry,
    GuildMember,
    GuildMemberRole,
    Message,
    User,
    generate_id,
    generate_timestamp,
    outbox,
)
from sqlalchemy import delete, select, update
from src.channel.schemas import GuildChannelCreate
from src.channel.service import ChannelService
from src.demo import seed
from src.guild import audit
from src.guild.audit import AUDIT_PAGE, AuditLogService
from src.guild.invite_links import InviteLinkService
from src.guild.schemas import GuildUpdate, InviteLinkCreate
from src.guild.service import GuildService
from src.message.service import MessageService
from src.utils.exceptions import ForbiddenException, NotFoundException
from tests.service_db import run, side_effects, world
from tests.test_guild_service import MODERATOR, a_guild


async def entries(w, user, guild_id, before=None):
    return await w.call(AuditLogService, "list_entries", user, guild_id, before)


async def summary(w, user, guild_id):
    """Oldest first, which is the order the test did things in."""
    return [
        (e.action, e.actor_username, e.target_username, e.details)
        for e in reversed(await entries(w, user, guild_id))
    ]


async def add_message(w, channel_id, author) -> str:
    message_id = generate_id()
    async with w.session() as db:
        db.add(
            Message(
                id=message_id,
                content="secret",
                sender_id=author.id,
                channel_id=channel_id,
                seq=1,
                change_seq=1,
            )
        )
        await db.commit()
    return message_id


def test_every_kind_of_change_is_recorded(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            owner, admin, mod, mem = p["owner"], p["admin"], p["mod"], p["mem"]
            await w.call(
                GuildService,
                "update_guild",
                admin,
                guild_id,
                GuildUpdate(name="New", description="e"),
            )
            await w.call(GuildService, "update_member_role", admin, guild_id, mem.id, MODERATOR)
            channel = await w.call(
                ChannelService,
                "create_guild_channel",
                admin,
                guild_id,
                GuildChannelCreate(name="plans", type=ChannelType.GUILD_TEXT),
            )
            message_id = await add_message(w, channel.id, mem)
            await w.call(MessageService, "delete_message", admin, message_id)
            await w.call(ChannelService, "delete_guild_channel", admin, str(channel.id))
            await w.call(GuildService, "remove_guild_member", admin, guild_id, mod.id)
            await w.call(GuildService, "remove_guild_member", admin, guild_id, mem.id, ban=True)
            await w.call(GuildService, "remove_ban", owner, guild_id, mem.id)
            await w.call(GuildService, "transfer_ownership", owner, guild_id, admin.id)
            assert await summary(w, owner, guild_id) == [
                ("guild_renamed", "admin", None, {"from": "Guild", "to": "New"}),
                ("description_changed", "admin", None, {}),
                ("role_changed", "admin", "mem", {"from": "member", "to": "moderator"}),
                ("channel_created", "admin", None, {"channel": "plans"}),
                ("message_deleted", "admin", "mem", {"channel": "plans"}),
                ("channel_deleted", "admin", None, {"channel": "plans"}),
                ("member_kicked", "admin", "mod", {}),
                ("member_banned", "admin", "mem", {}),
                ("ban_lifted", "owner", "mem", {}),
                ("ownership_transferred", "owner", "admin", {}),
            ]

    run(scenario())


def test_revoking_a_link_is_recorded_only_for_someone_elses(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            for maker in ("admin", "mem"):
                link = await w.call(
                    InviteLinkService, "create_link", p[maker], guild_id, InviteLinkCreate()
                )
                await w.call(InviteLinkService, "revoke_link", p["admin"], guild_id, link.code)
            # The code is a credential, so it is not in the entry
            assert await summary(w, p["owner"], guild_id) == [
                ("invite_link_revoked", "admin", "mem", {})
            ]

    run(scenario())


def test_icon_changes_are_recorded(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            await w.call(GuildService, "clear_icon", p["owner"], guild_id)  # there was none
            await w.call(GuildService, "_swap_icon", p["owner"], guild_id, "guild-icons/x.webp")
            await w.call(GuildService, "clear_icon", p["owner"], guild_id)
            assert [e[0] for e in await summary(w, p["owner"], guild_id)] == [
                "icon_changed",
                "icon_removed",
            ]

    run(scenario())


def test_what_changes_nothing_or_is_your_own_business_is_not_recorded(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            owner, mem = p["owner"], p["mem"]
            channel_id = (await w.guild_channels(guild_id))[0].id
            await w.call(GuildService, "update_guild", owner, guild_id, GuildUpdate(name="Guild"))
            await w.call(
                GuildService, "update_member_role", owner, guild_id, mem.id, GuildMemberRole.MEMBER
            )
            await w.call(
                MessageService, "delete_message", mem, await add_message(w, channel_id, mem)
            )
            await w.call(GuildService, "leave_guild", mem, guild_id)
            # An id that is no account: a 204, and nothing written
            await w.call(
                GuildService, "remove_guild_member", owner, guild_id, generate_id(), ban=True
            )
            assert await entries(w, owner, guild_id) == []

            await w.call(GuildService, "remove_guild_member", owner, guild_id, mem.id, ban=True)
            await w.call(GuildService, "remove_guild_member", owner, guild_id, mem.id, ban=True)
            assert len(await entries(w, owner, guild_id)) == 1

    run(scenario())


def test_a_change_that_fails_leaves_no_entry(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)

            async def broken(*_args):
                raise RuntimeError("the database went away")

            with monkeypatch.context() as patch:
                patch.setattr(outbox, "add", broken)
                with pytest.raises(RuntimeError):
                    await w.call(
                        GuildService, "remove_guild_member", p["owner"], guild_id, p["mem"].id
                    )
            assert await entries(w, p["owner"], guild_id) == []
            assert await w.scalar(
                select(GuildMember.user_id).where(GuildMember.user_id == p["mem"].id)
            )

    run(scenario())


def test_only_admins_read_it(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            for name in ("owner", "admin"):
                assert await entries(w, p[name], guild_id) == []
            for name in ("mod", "mem"):
                with pytest.raises(ForbiddenException):
                    await entries(w, p[name], guild_id)
            with pytest.raises(NotFoundException):
                await entries(w, p["out"], guild_id)

    run(scenario())


def test_pages_do_not_repeat_or_skip_and_stay_in_their_guild(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            other = await w.guild(p["owner"], "Other")
            async with w.session() as db, db.begin():
                for i in range(AUDIT_PAGE + 3):
                    for guild in (guild_id, other):
                        audit.record(
                            db,
                            guild,
                            p["owner"],
                            audit.AuditAction.CHANNEL_CREATED,
                            details={"channel": f"{guild}-{i}"},
                        )
                    await db.flush()
            first = await entries(w, p["owner"], guild_id)
            rest = await entries(w, p["owner"], guild_id, first[-1].id)
            assert (len(first), len(rest)) == (AUDIT_PAGE, 3)
            assert [e.details["channel"] for e in first + rest] == [
                f"{guild_id}-{i}" for i in reversed(range(AUDIT_PAGE + 3))
            ]

    run(scenario())


def test_a_deleted_account_is_no_longer_named(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            await w.call(GuildService, "remove_guild_member", p["mod"], guild_id, p["mem"].id)
            async with w.session() as db, db.begin():
                await db.execute(delete(User).where(User.id == p["mem"].id))
            assert await summary(w, p["owner"], guild_id) == [("member_kicked", "mod", None, {})]

    run(scenario())


def test_old_entries_are_purged(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, p = await a_guild(w)
            for name in ("mem", "mod"):
                await w.call(GuildService, "remove_guild_member", p["owner"], guild_id, p[name].id)
            async with w.session() as db, db.begin():
                await db.execute(
                    update(GuildAuditEntry)
                    .where(GuildAuditEntry.target_id == p["mem"].id)
                    .values(
                        created_at=generate_timestamp(-audit.AUDIT_RETENTION - timedelta(minutes=1))
                    )
                )
            assert await audit.purge_audit_log(w.sessions) == 1
            assert [e.target_username for e in await entries(w, p["owner"], guild_id)] == ["mod"]

    run(scenario())


def test_a_visitors_entries_do_not_greet_the_next_one(side_effects):
    async def scenario():
        async with world() as w:
            async with w.session() as db:
                demo = await seed.reset_demo_state(db)
                await db.commit()
            guild_id = await w.scalar(
                select(Channel.guild_id).where(Channel.guild_id.is_not(None)).limit(1)
            )
            async with w.session() as db, db.begin():
                db.add(GuildAuditEntry(guild_id=guild_id, actor_id=demo.id, action="guild_renamed"))
            async with w.session() as db:
                await seed.reset_demo_state(db)
                await db.commit()
            assert await w.scalars(select(GuildAuditEntry.id)) == []

    run(scenario())
