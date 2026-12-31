"""The membership query sends its own list of ids; only Postgres checks their types."""

import os
from datetime import UTC, datetime

import pytest
from libs.db import Channel, ChannelType, generate_id
from sqlalchemy import update
from src.voice.reconcile import _non_members
from tests.service_db import run
from tests.test_membership_races_postgres import scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


def test_only_non_members_and_deleted_channels_are_named():
    async def scenario():
        async with scratch() as w:
            ann, bob = await w.user("ann"), await w.user("bob")
            open_dm = str(await w.channel(ChannelType.DM, ann, bob))
            deleted = str(await w.channel(ChannelType.DM, ann, bob))
            async with w.session() as db:
                await db.execute(
                    update(Channel)
                    .where(Channel.id == deleted)
                    .values(deleted_at=datetime.now(UTC))
                )
                await db.commit()
            stranger, member = str(generate_id()), str(ann.id)
            asked = [(open_dm, member), (open_dm, stranger), (deleted, member)]
            assert await _non_members(w.sessions, asked) == {
                (open_dm, stranger),
                (deleted, member),
            }
            assert await _non_members(w.sessions, asked[:1]) == set()

    run(scenario())
