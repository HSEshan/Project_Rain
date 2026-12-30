"""Read states must not cost more as a channel's history grows.
TEST_POSTGRES_URL must allow CREATE DATABASE."""

import os
from uuid import UUID

import pytest
from libs.db import Channel, ChannelMember, ChannelType, Message, conversations, generate_timestamp
from sqlalchemy import insert, text
from sqlalchemy.dialects import postgresql
from src.channel.repository import ChannelRepository
from tests.service_db import run
from tests.test_membership_races_postgres import scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)

HISTORY = 3000


def rows_read(node) -> float:
    """Rows of `messages` a plan looked at, kept or thrown away."""
    own = 0
    if node.get("Relation Name") == "messages":
        dropped = node.get("Rows Removed by Filter", 0)
        own = (node["Actual Rows"] + dropped) * node["Actual Loops"]
    return own + sum(rows_read(child) for child in node.get("Plans", []))


def test_a_long_history_is_not_read_to_find_the_newest_and_the_unread():
    async def scenario():
        async with scratch() as w:
            me, other = await w.user("me"), await w.user("other")
            # How much is unread, and whether the newest message is deleted
            shapes = [(0, False), (5, False), (5, True), (0, True)]
            ids = [f"{n}0000000-0000-4000-8000-000000000000" for n in range(1, 6)]
            async with w.session() as db, db.begin():
                await db.execute(
                    insert(Channel), [{"id": i, "type": ChannelType.GROUP_DM} for i in ids]
                )
                # The last channel stays empty
                for channel_id, (unread, deleted) in zip(ids, shapes):
                    db.add(
                        ChannelMember(
                            channel_id=channel_id, user_id=me.id, last_read_seq=HISTORY - unread
                        )
                    )
                    await db.execute(
                        insert(Message),
                        [
                            {
                                "channel_id": channel_id,
                                "sender_id": me.id if seq % 2 else other.id,
                                "content": "x",
                                "seq": seq,
                                "change_seq": seq,
                                "deleted_at": (
                                    generate_timestamp() if deleted and seq == HISTORY else None
                                ),
                            }
                            for seq in range(1, HISTORY + 1)
                        ],
                    )
                db.add(ChannelMember(channel_id=ids[-1], user_id=me.id, last_read_seq=0))

            async with w.session() as db:
                await db.execute(text("ANALYZE"))
                states = {
                    s["channel_id"]: s for s in await conversations.get_read_states(db, me.id)
                }
                assert set(states) == set(ids)
                for channel_id, (unread, deleted) in zip(ids, shapes):
                    state = states[channel_id]
                    assert state["last_message_seq"] == HISTORY - deleted
                    assert state["last_message_at"] is not None
                    assert state["unread_count"] == await ChannelRepository.count_unread(
                        db, me.id, channel_id, HISTORY - unread
                    )
                empty = states[ids[-1]]
                assert (empty["last_message_seq"], empty["last_message_at"]) == (0, None)
                assert empty["unread_count"] == 0

                sql = conversations._READ_STATES.params(user_id=UUID(str(me.id))).compile(
                    dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
                )
                plan = await db.scalar(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}"))
                assert rows_read(plan[0]["Plan"]) < 100

    run(scenario())
