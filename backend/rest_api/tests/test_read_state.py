"""Read positions: a message number per membership, only ever moving forward.

Everything numbered at or below `last_read_seq` has been read, and the unread
count is other people's visible messages after it. A number cannot run ahead of
the server's clock or tie with another message, which is why it replaced a time.
"""

from datetime import datetime, timedelta, timezone

import pytest
from libs.db import ChannelMember, Message
from libs.event.schema import EventAction
from sqlalchemy import select
from src.channel.repository import ChannelRepository
from src.channel.schemas import MarkRead
from src.channel.service import ChannelService
from src.message.service import MessageService
from src.utils.exceptions import NotFoundException
from tests.service_db import run, side_effects, world  # noqa: F401
from tests.test_message_service import guild_text, head, post


async def state(w, user, channel_id) -> dict:
    async with w.session() as db:
        rows = await ChannelRepository.get_read_states(db, user.id)
    return next(r for r in rows if r["channel_id"] == str(channel_id))


async def seq_of(w, message_id) -> int:
    return await w.scalar(select(Message.seq).where(Message.id == message_id))


def mark(w, user, channel_id, **body):
    return w.call(ChannelService, "mark_read", user, str(channel_id), MarkRead(**body))


def test_a_new_member_has_read_everything_before_them(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, text, p = await guild_text(w)
            await post(w, text, p["mem"], content="before")
            late = await w.user("late")
            await w.member(guild_id, late)
            row = await state(w, late, text)
            assert row["last_read_seq"] == await head(w, text) == 1
            assert row["unread_count"] == 0
            await post(w, text, p["mem"], content="after")
            assert (await state(w, late, text))["unread_count"] == 1

    run(scenario())


def test_a_membership_needs_a_read_position(side_effects):
    # No default, so a code path that forgets `joining` fails loudly instead
    # of showing someone a channel's whole history as unread.
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            async with w.session() as db:
                db.add(ChannelMember(channel_id=text, user_id=p["out"].id))
                with pytest.raises(Exception):
                    await db.flush()

    run(scenario())


def test_reading_moves_forward_only_and_counts_what_is_left(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            a = await post(w, text, p["mem"], content="a")
            await post(w, text, p["mem"], content="b")
            await post(w, text, p["mem2"], content="mine")
            await post(w, text, p["mem"], content="c")
            assert (await state(w, p["mem2"], text))["unread_count"] == 3

            read = await mark(w, p["mem2"], text, seq=await seq_of(w, a))
            assert (read.last_read_seq, read.unread_count) == (1, 2)
            assert (await state(w, p["mem2"], text))["unread_count"] == 2

            back = await mark(w, p["mem2"], text, seq=0)
            assert (back.last_read_seq, back.unread_count) == (1, 2)

            everything = await mark(w, p["mem2"], text)
            assert everything.last_read_seq == await head(w, text)
            assert everything.unread_count == 0

    run(scenario())


def test_a_position_past_the_counter_is_capped(side_effects):
    # Otherwise a client could mark messages read before they exist
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            await post(w, text, p["mem"], content="a")
            read = await mark(w, p["mem2"], text, seq=1000)
            assert read.last_read_seq == await head(w, text) == 1
            await post(w, text, p["mem"], content="later")
            assert (await state(w, p["mem2"], text))["unread_count"] == 1

    run(scenario())


def test_the_deprecated_time_reads_up_to_the_messages_before_it(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            then = datetime(2026, 1, 1, tzinfo=timezone.utc)
            await post(w, text, p["mem"], content="old", created_at=then)
            await post(w, text, p["mem"], content="new")
            read = await mark(w, p["mem2"], text, up_to=then + timedelta(seconds=1))
            assert (read.last_read_seq, read.unread_count) == (1, 1)
            # Both forms sent: the number wins
            both = await mark(w, p["mem2"], text, seq=2, up_to=then)
            assert both.last_read_seq == 2

    run(scenario())


def test_the_newest_message_is_the_newest_visible_one(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            empty = await state(w, p["mem2"], text)
            assert (empty["last_message_seq"], empty["last_message_at"]) == (0, None)
            await post(w, text, p["mem"], content="kept")
            gone = await post(w, text, p["mem"], content="gone")
            assert (await state(w, p["mem2"], text))["last_message_seq"] == 2
            await w.call(MessageService, "delete_message", p["mem"], gone)
            row = await state(w, p["mem2"], text)
            assert row["last_message_seq"] == 1 and row["unread_count"] == 1

    run(scenario())


def test_reading_tells_the_readers_other_tabs_the_number(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            await post(w, text, p["mem"], content="a")
            await mark(w, p["mem2"], text)
            [event] = side_effects.events
            assert event.metadata["action"] == EventAction.READ_STATE_UPDATED.value
            assert event.metadata["last_read_seq"] == 1
            assert side_effects.recipients() == {str(p["mem2"].id)}
            with pytest.raises(NotFoundException):
                await mark(w, p["out"], text)

    run(scenario())
