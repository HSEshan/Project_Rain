"""Real READ COMMITTED races. TEST_POSTGRES_URL must allow CREATE DATABASE."""

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from libs.db import (
    Base,
    Channel,
    ChannelMember,
    ChannelType,
    Guild,
    GuildInviteLink,
    GuildMember,
    GuildMemberRole,
    Message,
)
from sqlalchemy import make_url, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from src.channel.schemas import GroupDMMemberAdd, GroupDMUpdate, GuildChannelCreate
from src.channel.service import ChannelService
from src.guild.audit import AuditLogService
from src.guild.invite_links import MAX_LINKS_PER_GUILD, InviteLinkService
from src.guild.repository import GuildRepository
from src.guild.schemas import GuildUpdate, InviteLinkCreate
from src.guild.service import GuildService
from src.message.schemas import MessageEdit
from src.message.service import MessageService
from src.utils.exceptions import (
    AlreadyExistsException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from tests.service_db import World, run, side_effects

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


@asynccontextmanager
async def scratch():
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    assert url.drivername == "postgresql+asyncpg"
    name = "membership_" + uuid4().hex
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f"CREATE DATABASE {name}")
        try:
            engine = create_async_engine(url.set(database=name), isolation_level="READ COMMITTED")
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                yield World(engine)
            finally:
                await engine.dispose()
        finally:
            async with admin.connect() as conn:
                await conn.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.dispose()


async def race(w, first, second, error=None, *, pause_write=False, pause_after=1):
    """Pause the first request after its parent lock until the other really waits."""
    async with w.engine.connect() as connection:
        pid = await connection.scalar(text("SELECT pg_backend_pid()"))
        await connection.commit()
        ready = asyncio.Event()
        checked = asyncio.Event()
        committed = asyncio.Event()

        class Follower(AsyncSession):
            # If authorization did not wait, commit the revocation before the write.
            async def execute(self, statement, *args, **kwargs):
                if statement.is_update:
                    checked.set()
                    await committed.wait()
                return await super().execute(statement, *args, **kwargs)

            async def flush(self, *args, **kwargs):
                if any(isinstance(row, GuildMember) for row in self.new):
                    checked.set()
                    await committed.wait()
                return await super().flush(*args, **kwargs)

        class Leader(AsyncSession):
            statements = 0

            async def execute(self, statement, *args, **kwargs):
                result = await super().execute(statement, *args, **kwargs)
                self.statements += 1
                if self.statements == pause_after:
                    ready.set()
                    probe = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
                    while not (await super().execute(probe, {"pid": pid})).scalar_one():
                        if checked.is_set():
                            break
                        if follower.done():
                            await follower
                            pytest.fail("second request did not wait for the parent")
                        await asyncio.sleep(0.01)
                return result

        async def follow():
            await ready.wait()
            session = Follower if pause_write else AsyncSession
            async with session(connection, expire_on_commit=False, autoflush=False) as db:
                if error is None:
                    return await second(db)
                with pytest.raises(error):
                    await second(db)

        follower = asyncio.create_task(follow())
        try:
            async with Leader(w.engine, expire_on_commit=False, autoflush=False) as db:
                result = await asyncio.wait_for(first(db), timeout=15)
            committed.set()
            await asyncio.wait_for(follower, timeout=15)
            return result
        finally:
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)


@pytest.mark.parametrize("transfer_first", [True, False])
def test_transfer_and_leave(transfer_first, side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            gid = await w.guild(a)
            await w.member(gid, b)

            async def transfer(db):
                await GuildService(db).transfer_ownership(a, gid, b.id)

            async def leave(db):
                await GuildService(db).leave_guild(b, gid)

            if transfer_first:
                await race(w, transfer, leave, ForbiddenException)
            else:
                await race(w, leave, transfer, NotFoundException)
            owner = await w.scalar(select(Guild.owner_id))
            assert str(owner) == (b.id if transfer_first else a.id)
            assert owner in await w.scalars(select(GuildMember.user_id))

    run(scenario())


@pytest.mark.parametrize("action", ["join", "leave", "delete"])
def test_channel_and_roster(action, side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            gid = await w.guild(a)
            if action != "join":
                await w.member(gid, b)

            async def change(db):
                if action == "join":
                    async with db.begin():
                        await GuildRepository.join_guild(db, gid, b.id)
                elif action == "leave":
                    await GuildService(db).leave_guild(b, gid)
                else:
                    await GuildService(db).delete_guild(a, gid)

            async def create(db):
                data = GuildChannelCreate(name="new", type=ChannelType.GUILD_TEXT)
                return await ChannelService(db).create_guild_channel(a, gid, data)

            if action == "delete":
                await race(w, change, create, NotFoundException)
                assert not await w.scalars(select(Channel.id).where(Channel.deleted_at.is_(None)))
                assert not await w.scalars(select(Guild.id).where(Guild.deleted_at.is_(None)))
            else:
                channel = await race(w, create, change)
                members = await w.scalars(
                    select(ChannelMember.user_id).where(ChannelMember.channel_id == channel.id)
                )
                assert set(members) == set(await w.scalars(select(GuildMember.user_id)))
                assert (b.id in map(str, members)) == (action == "join")

    run(scenario())


def test_final_leaves(side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            group = await w.channel(ChannelType.GROUP_DM, a, b)
            async with w.session() as db, db.begin():
                db.add(Message(content="hi", sender_id=a.id, channel_id=group, seq=1, change_seq=1))
            await race(
                w,
                lambda db: ChannelService(db).leave_group_dm(a, group),
                lambda db: ChannelService(db).leave_group_dm(b, group),
            )
            assert not await w.scalars(select(Channel.id).where(Channel.deleted_at.is_(None)))
            assert not await w.scalars(select(ChannelMember.id))

    run(scenario())


@pytest.mark.parametrize("duplicate", [True, False])
def test_group_additions(duplicate, side_effects):
    async def scenario():
        async with scratch() as w:
            people = [await w.user(f"user{i}") for i in range(11)]
            a, b, c = people[0], people[9], people[10]
            group = await w.channel(ChannelType.GROUP_DM, *people[: 2 if duplicate else 9])
            await w.friends(a, b)
            await w.friends(a, c)

            async def add(db, user):
                data = GroupDMMemberAdd(user_id=user.id)
                await ChannelService(db).add_group_dm_member(a, group, data)

            await race(
                w,
                lambda db: add(db, b),
                lambda db: add(db, b if duplicate else c),
                AlreadyExistsException if duplicate else BadRequestException,
            )
            ids = await w.scalars(select(ChannelMember.user_id))
            assert len(ids) == len(set(ids)) == (3 if duplicate else 10)
            assert b.id in map(str, ids)

    run(scenario())


@pytest.mark.parametrize("leave", [True, False])
def test_link_creation(leave, side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            gid = await w.guild(a)
            await w.member(gid, b)

            async def create(db):
                await InviteLinkService(db).create_link(b, gid, InviteLinkCreate())

            if leave:
                await race(
                    w, lambda db: GuildService(db).leave_guild(b, gid), create, NotFoundException
                )
                assert not await w.scalars(select(GuildInviteLink.code))
            else:
                async with w.session() as db, db.begin():
                    db.add_all(
                        [
                            GuildInviteLink(code=str(i), guild_id=gid, creator_id=a.id)
                            for i in range(MAX_LINKS_PER_GUILD - 1)
                        ]
                    )
                await race(w, create, create, BadRequestException)
                assert len(await w.scalars(select(GuildInviteLink.code))) == MAX_LINKS_PER_GUILD

    run(scenario())


def test_two_renames_at_once_record_one_consistent_history(side_effects):
    async def scenario():
        async with scratch() as w:
            owner = await w.user("owner")
            guild = await w.guild(owner, "First")

            async def second(db):
                await GuildService(db).update_guild(owner, guild, GuildUpdate(name="Second"))

            async def third(db):
                await GuildService(db).update_guild(owner, guild, GuildUpdate(name="Third"))

            await race(w, second, third)
            log = await w.call(AuditLogService, "list_entries", owner, guild)
            assert [e.details for e in reversed(log)] == [
                {"from": "First", "to": "Second"},
                {"from": "Second", "to": "Third"},
            ]

    run(scenario())


def test_rename_after_departure(side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            group = await w.channel(ChannelType.GROUP_DM, a, b)
            await race(
                w,
                lambda db: ChannelService(db).leave_group_dm(b, group),
                lambda db: ChannelService(db).update_group_dm(b, group, GroupDMUpdate(name="late")),
                NotFoundException,
            )

    run(scenario())


@pytest.mark.parametrize("action", ["edit", "delete", "kick", "moderate", "promote"])
def test_message_after_departure_or_demotion(action, side_effects):
    async def scenario():
        async with scratch() as w:
            owner, actor, author = [await w.user(name) for name in ("alice", "bob", "carol")]
            gid = await w.guild(owner)
            await w.member(gid, actor, GuildMemberRole.MODERATOR)
            await w.member(gid, author)
            channel = next(
                c for c in await w.guild_channels(gid) if c.type == ChannelType.GUILD_TEXT
            )
            moderate = action in ("moderate", "promote")
            async with w.session() as db, db.begin():
                message = Message(
                    content="hi",
                    sender_id=author.id if moderate else actor.id,
                    channel_id=channel.id,
                    seq=1,
                    change_seq=1,
                )
                db.add(message)
                await db.flush()
                mid = str(message.id)

            async def revoke(db):
                if action == "kick":
                    await GuildService(db).remove_guild_member(owner, gid, actor.id)
                elif action == "promote":
                    await GuildService(db).update_member_role(
                        owner, gid, author.id, GuildMemberRole.MODERATOR
                    )
                elif moderate:
                    await GuildService(db).update_member_role(
                        owner, gid, actor.id, GuildMemberRole.MEMBER
                    )
                else:
                    await GuildService(db).leave_guild(actor, gid)

            async def write(db):
                if action == "edit":
                    await MessageService(db).edit_message(actor, mid, MessageEdit(content="late"))
                else:
                    await MessageService(db).delete_message(actor, mid)

            await race(
                w,
                revoke,
                write,
                ForbiddenException if moderate else NotFoundException,
                pause_write=True,
            )

    run(scenario())


def test_accept_after_decline(side_effects):
    async def scenario():
        async with scratch() as w:
            a, b = await w.user("alice"), await w.user("bob")
            gid = await w.guild(a)
            invite = await w.call(GuildService, "create_guild_invite", a, gid, b.id)
            iid = str(invite.invite_id)
            await race(
                w,
                lambda db: GuildService(db).decline_guild_invite(b, iid),
                lambda db: GuildService(db).accept_guild_invite(b, iid),
                NotFoundException,
                pause_write=True,
            )

    run(scenario())
