"""Two gateways numbering messages in the same channels must not deadlock.
TEST_POSTGRES_URL must allow CREATE DATABASE."""

import asyncio
import os

import pytest
from libs.db import Channel, ChannelType, allocate_seqs
from sqlalchemy import select, text
from tests.service_db import run
from tests.test_membership_races_postgres import scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


def test_a_batch_locks_its_channels_in_id_order():
    # The higher id is stored first, so a plain UPDATE would lock it first
    low, high = (f"{digit * 8}-0000-4000-8000-000000000000" for digit in "0f")

    async def scenario():
        async with scratch() as w:
            for channel_id in (high, low):
                async with w.session() as db, db.begin():
                    db.add(Channel(id=channel_id, type=ChannelType.DM))

            async with (
                w.session() as holder,
                w.session() as batch,
                w.session() as other,
                asyncio.timeout(10),
                asyncio.TaskGroup() as group,
            ):
                await holder.execute(select(Channel).where(Channel.id == low).with_for_update())
                pid = await batch.scalar(text("SELECT pg_backend_pid()"))
                numbering = group.create_task(allocate_seqs(batch, [high, low, high]))
                blocked = text("SELECT cardinality(pg_blocking_pids(:pid)) > 0")
                while not await holder.scalar(blocked, {"pid": pid}):
                    await asyncio.sleep(0.01)

                # Waiting for the low one, it must not hold the high one yet
                await other.execute(
                    select(Channel).where(Channel.id == high).with_for_update(nowait=True)
                )
                await other.rollback()
                await holder.rollback()
                assert await numbering == {high: [1, 2], low: [1]}

    run(scenario())
