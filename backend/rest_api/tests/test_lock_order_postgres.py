"""Force the second transaction to wait in Postgres before releasing the first."""

import asyncio
import os
import random
from unittest.mock import AsyncMock

import pytest
from libs.db import (
    Channel,
    ChannelMember,
    ChannelType,
    Guild,
    GuildMember,
    GuildMemberRole,
    Message,
    allocate_seqs,
    generate_timestamp,
)
from sqlalchemy import select, text, update
from src.auth.utils import CurrentUser
from src.channel.schemas import GuildChannelCreate
from src.channel.service import ChannelService
from src.demo import seed
from src.guild.repository import GuildRepository
from src.guild.service import GuildService
from src.message.purge import purge_tombstones_once
from src.message.schemas import MessageEdit
from src.message.service import MessageService
from tests.service_db import run, side_effects
from tests.test_membership_races_postgres import race, scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


async def reset(db):
    async with db.begin():
        account = await seed.reset_demo_state(db)
        return CurrentUser(id=str(account.id), name=account.username, email=account.email)


@pytest.mark.parametrize("operation", ["delete guild", "edit DM"])
def test_reset_waits_for_parent(operation, side_effects, monkeypatch):
    monkeypatch.setattr(seed, "get_password_hash", AsyncMock(return_value="x"))

    async def scenario():
        async with scratch() as w:
            async with w.session() as db:
                demo = await reset(db)
            if operation == "delete guild":
                gid = str(await w.scalar(select(Guild.id)))
                # Restoring a promoted companion writes a member during seed repair.
                async with w.session() as db, db.begin():
                    await db.execute(
                        update(GuildMember)
                        .where(GuildMember.user_id != demo.id)
                        .values(role=GuildMemberRole.MODERATOR)
                    )

                async def remove(db):
                    await GuildService(db).delete_guild(demo, gid)

                await race(w, remove, reset)
                assert str(await w.scalar(select(Guild.id))) != gid
            else:
                mid = await w.scalar(
                    select(Message.id)
                    .join(Channel, Channel.id == Message.channel_id)
                    .where(Channel.type == ChannelType.DM, Message.sender_id == demo.id)
                    .limit(1)
                )

                async def edit(db):
                    await MessageService(db).edit_message(
                        demo, str(mid), MessageEdit(content="edited")
                    )

                # The first query looks up a guild. The second locks the DM.
                await race(w, edit, reset, pause_after=2)
                assert await w.scalar(select(Message.id).where(Message.id == mid)) is None

    run(scenario())


def test_join_against_commit_recovery(side_effects):
    async def scenario():
        async with scratch() as w:
            owner, guest = await w.user("owner"), await w.user("guest")
            gid = await w.guild(owner)
            low, high = sorted(c.id for c in await w.guild_channels(gid))
            # Put the smaller id last in a sequential scan.
            async with w.session() as db, db.begin():
                await db.execute(update(Channel).where(Channel.id == low).values(last_seq=1))

            async def recover(db):
                # Split committed()'s ordered FOR UPDATE scan between its two rows.
                async with db.begin():
                    for cid in (low, high):
                        await db.execute(
                            select(Channel.id).where(Channel.id == cid).with_for_update()
                        )

            async def join(db):
                async with db.begin():
                    await db.execute(text("SET LOCAL enable_indexscan = off"))
                    await db.execute(text("SET LOCAL enable_bitmapscan = off"))
                    await GuildRepository.join_guild(db, gid, guest.id)

            await race(w, recover, join)

    run(scenario())


@pytest.mark.parametrize("other", ["join", "create", "delete"])
def test_join_serializes_guild_changes(other, side_effects):
    async def scenario():
        async with scratch() as w:
            owner, guest, third = (
                await w.user("owner"),
                await w.user("guest"),
                await w.user("third"),
            )
            gid = await w.guild(owner)
            cid = str((await w.guild_channels(gid))[0].id)

            async def join(db):
                async with db.begin():
                    await GuildRepository.join_guild(db, gid, guest.id)

            async def change(db):
                if other == "join":
                    async with db.begin():
                        await GuildRepository.join_guild(db, gid, third.id)
                elif other == "create":
                    await ChannelService(db).create_guild_channel(
                        owner, gid, GuildChannelCreate(name="extra", type=ChannelType.GUILD_TEXT)
                    )
                else:
                    await ChannelService(db).delete_guild_channel(owner, cid)

            await race(w, join, change)
            active = set(await w.scalars(select(Channel.id).where(Channel.deleted_at.is_(None))))
            for user in [guest, third] if other == "join" else [guest]:
                assert (
                    set(
                        await w.scalars(
                            select(ChannelMember.channel_id).where(ChannelMember.user_id == user.id)
                        )
                    )
                    == active
                )

    run(scenario())


@pytest.mark.parametrize("operation", ["send", "purge"])
def test_reset_against_channel_writers(operation, side_effects, monkeypatch):
    monkeypatch.setattr(seed, "get_password_hash", AsyncMock(return_value="x"))

    async def scenario():
        async with scratch() as w:
            async with w.session() as db:
                demo = await reset(db)
            low = str(
                await w.scalar(select(Message.channel_id).order_by(Message.channel_id).limit(1))
            )
            if operation == "send":
                high = "ffffffff-ffff-4fff-bfff-ffffffffffff"
                async with w.session() as db, db.begin():
                    gid = await db.scalar(select(Guild.id))
                    db.add(
                        Channel(id=high, guild_id=gid, type=ChannelType.GUILD_TEXT, name="extra")
                    )
                    await db.flush()
                    db.add(ChannelMember.joining(high, demo.id))

                async def send(db):
                    async with db.begin():
                        # Pause after the first row of the allocator's ordered scan.
                        await db.execute(
                            select(Channel.id)
                            .where(Channel.id == low)
                            .with_for_update(key_share=True)
                        )
                        numbers = await allocate_seqs(db, [low, high])
                        for cid in (low, high):
                            seq = numbers[cid][0]
                            db.add(
                                Message(
                                    channel_id=cid,
                                    sender_id=demo.id,
                                    content="sent",
                                    seq=seq,
                                    change_seq=seq,
                                )
                            )

                await race(w, send, reset)
            else:
                async with w.session() as db, db.begin():
                    await db.execute(
                        update(Message)
                        .where(Message.channel_id == low)
                        .values(deleted_at=generate_timestamp())
                    )

                async def purge(db):
                    return await purge_tombstones_once(db, generate_timestamp())

                # If reset already holds the messages the purge skips them.
                assert await race(w, purge, reset) > 0

    run(scenario())


@pytest.mark.skipif(os.getenv("RAIN_STRESS") != "1", reason="requires RAIN_STRESS=1")
def test_mixed_writers(side_effects, monkeypatch):
    from pathlib import Path

    from libs.event.schema import Event, EventType, TargetType
    from src.guild.invite_links import InviteLinkService
    from src.guild.schemas import InviteLinkCreate
    from src.utils.exceptions import AlreadyExistsException, ForbiddenException, NotFoundException

    # Run from a checkout so the opt-in workload uses the gateway's real batch writer.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from ws_gateway.src.message.dispatcher import MessageEventDispatcher

    monkeypatch.setattr(seed, "get_password_hash", AsyncMock(return_value="x"))
    dispatcher = MessageEventDispatcher()
    operations = [
        "send",
        "edit",
        "delete",
        "kick",
        "ban",
        "unban",
        "role",
        "invite",
        "join",
        "create",
        "drop",
        "reset",
        "purge",
    ]
    expected = {
        "edit": {"Message not found"},
        "delete": {"Message not found"},
        "role": {"Member not found"},
        "kick": {"Member not found"},
        "unban": {"That user is not banned"},
        "join": {"You are banned from this guild"},
        "invite": {
            "User is already a member of this guild",
            "User already has an invite to this guild",
            "That user is banned from this guild",
        },
        "drop": {"Channel not found", "You are not a member of this channel"},
    }

    async def scenario():
        async with scratch() as w:
            async with w.session() as db:
                demo = await reset(db)
            demo_gid = str(await w.scalar(select(Guild.id)))
            owner = await w.user("owner")
            guests = [await w.user(f"guest{i}") for i in range(8)]
            links = {}
            for i in range(2):
                gid = await w.guild(owner, f"room{i}")
                link = await w.call(
                    InviteLinkService, "create_link", owner, gid, InviteLinkCreate()
                )
                links[gid] = link.code
                for guest in guests[:4]:
                    await w.member(gid, guest)
            rooms = {}
            for gid in [*links, demo_gid]:
                rooms[gid] = next(
                    str(c.id)
                    for c in await w.guild_channels(gid)
                    if c.type == ChannelType.GUILD_TEXT
                )
            dm = str(
                await w.scalar(select(Channel.id).where(Channel.type == ChannelType.DM).limit(1))
            )
            completed = set()

            async def perform(op, rng):
                guest = rng.choice(guests)
                gid = rng.choice(list(links))
                if op == "reset":
                    async with w.session() as db:
                        await reset(db)
                elif op == "purge":
                    async with w.session() as db:
                        if not await purge_tombstones_once(db, generate_timestamp()):
                            return
                elif op in ("kick", "ban"):
                    await w.call(
                        GuildService, "remove_guild_member", owner, gid, guest.id, op == "ban"
                    )
                elif op == "unban":
                    await w.call(GuildService, "remove_ban", owner, gid, guest.id)
                elif op == "role":
                    role = rng.choice([GuildMemberRole.MODERATOR, GuildMemberRole.MEMBER])
                    await w.call(GuildService, "update_member_role", owner, gid, guest.id, role)
                elif op == "invite":
                    await w.call(GuildService, "create_guild_invite", owner, gid, guest.id)
                elif op == "join":
                    joined = await w.call(InviteLinkService, "accept", guest, links[gid])
                    if joined.already_member:
                        return
                else:
                    gid = rng.choice(list(rooms))
                    actor = demo if gid == demo_gid else owner
                    cid = dm if actor == demo and rng.randrange(2) else rooms[gid]
                    if op == "create":
                        data = GuildChannelCreate(name="temporary", type=ChannelType.GUILD_TEXT)
                        await w.call(ChannelService, "create_guild_channel", actor, gid, data)
                    elif op == "drop":
                        extra = await w.scalar(
                            select(Channel.id)
                            .where(
                                Channel.guild_id == gid,
                                Channel.name == "temporary",
                                Channel.deleted_at.is_(None),
                            )
                            .limit(1)
                        )
                        if not extra:
                            return
                        await w.call(ChannelService, "delete_guild_channel", actor, str(extra))
                    elif op == "send":
                        targets = (
                            [dm, rooms[demo_gid]] if actor == demo else [rooms[g] for g in links]
                        )
                        events = [
                            Event(
                                event_type=EventType.MESSAGE,
                                target_type=TargetType.CHANNEL,
                                target_id=target,
                                sender_id=actor.id,
                                text="hello",
                            )
                            for target in targets
                        ]
                        async with w.session() as db, db.begin():
                            assert await dispatcher.authorized(db, events) == events
                            assert await dispatcher.dispatch_events(db, events) == events
                        async with w.session() as db, db.begin():
                            # A reset or purge may already have removed a sent message.
                            await dispatcher.committed(db, events)
                    else:
                        mid = await w.scalar(
                            select(Message.id)
                            .where(
                                Message.channel_id == cid,
                                Message.sender_id == actor.id,
                                Message.deleted_at.is_(None),
                            )
                            .limit(1)
                        )
                        if not mid:
                            return
                        if op == "edit":
                            await w.call(
                                MessageService,
                                "edit_message",
                                actor,
                                str(mid),
                                MessageEdit(content="edited"),
                            )
                        else:
                            await w.call(MessageService, "delete_message", actor, str(mid))
                completed.add(op)

            deadline = asyncio.get_running_loop().time() + 20

            async def worker(index):
                rng = random.Random(12345 + index)
                while asyncio.get_running_loop().time() < deadline:
                    op = rng.choice(operations)
                    try:
                        await perform(op, rng)
                    except (AlreadyExistsException, NotFoundException, ForbiddenException) as exc:
                        if exc.detail not in expected.get(op, ()):
                            raise

            async with asyncio.timeout(40), asyncio.TaskGroup() as group:
                for index in range(12):
                    group.create_task(worker(index))
            assert completed == set(operations)

    run(scenario())
