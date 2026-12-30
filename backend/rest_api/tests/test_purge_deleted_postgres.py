"""Deleting and purging against real locks. TEST_POSTGRES_URL as in
test_membership_races_postgres.py."""

import asyncio
import os
from datetime import timedelta

import pytest
from libs.db import Channel, ChannelType, Message, allocate_seqs, generate_timestamp
from sqlalchemy import delete, select, text, update
from src.channel import purge
from src.channel.repository import ChannelRepository
from tests.service_db import run
from tests.test_membership_races_postgres import scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


async def a_group(w, owner):
    group = await w.channel(ChannelType.GROUP_DM, owner)
    async with w.session() as db, db.begin():
        db.add(Message(content="hi", sender_id=owner.id, channel_id=group, seq=1, change_seq=1))
        await db.execute(update(Channel).where(Channel.id == group).values(last_seq=1))
    return group


async def until_one_waits(w):
    async with asyncio.timeout(5):
        while True:
            async with w.session() as db:
                if await db.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                ):
                    return
            await asyncio.sleep(0.02)


def test_a_message_waiting_behind_a_delete_gets_no_number():
    async def scenario():
        async with scratch() as w:
            group = await a_group(w, await w.user("alice"))

            async def send():
                async with w.session() as db, db.begin():
                    return await allocate_seqs(db, [group])

            async with w.session() as db, db.begin():
                await ChannelRepository.delete_channels(db, [group])
                sending = asyncio.create_task(send())
                await until_one_waits(w)
            assert await sending == {}

    run(scenario())


def test_the_demo_reset_waits_for_a_purge_of_the_same_channel():
    async def scenario():
        async with scratch() as w:
            group = await a_group(w, await w.user("alice"))

            async def reset():
                async with w.session() as db, db.begin():
                    await ChannelRepository.erase_channels(db, [group])

            # The purge's order: the channel, then its messages
            async with w.session() as db, db.begin():
                await db.execute(select(Channel.id).where(Channel.id == group).with_for_update())
                resetting = asyncio.create_task(reset())
                await until_one_waits(w)
                await db.execute(delete(Message).where(Message.channel_id == group))
            await resetting
            assert await w.scalars(select(Channel.id)) == []

    run(scenario())


def test_the_purge_leaves_a_channel_in_use_for_the_next_run(monkeypatch):
    monkeypatch.setattr(purge.settings, "PURGE_DELETED", True)

    async def scenario():
        async with scratch() as w:
            alice = await w.user("alice")
            busy, _idle = await a_group(w, alice), await a_group(w, alice)
            async with w.session() as db, db.begin():
                await db.execute(
                    update(Channel).values(
                        deleted_at=generate_timestamp(
                            -purge.DELETED_RETENTION - timedelta(minutes=1)
                        )
                    )
                )
            async with w.session() as db, db.begin():
                await db.execute(select(Channel.id).where(Channel.id == busy).with_for_update())
                assert await purge.purge_deleted(w.sessions) == 1
            assert [str(i) for i in await w.scalars(select(Channel.id))] == [busy]
            assert await purge.purge_deleted(w.sessions) == 1
            assert await w.scalars(select(Message.id)) == []

    run(scenario())
