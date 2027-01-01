"""Reading, editing and deleting messages: whose they are and who outranks whom.

Editing is the author's alone. Deleting someone else's needs `MANAGE_MESSAGES`
over them in a guild, and is never possible in a DM. Anyone outside the channel
is told the message does not exist.
"""

from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from libs.db import (
    Attachment,
    Channel,
    ChannelType,
    GuildMemberRole,
    Message,
    allocate_seqs,
    generate_id,
)
from libs.media import PENDING_DELETE
from sqlalchemy import select, update
from src.media.service import MediaService
from src.message.cursor import encode_cursor
from src.message.purge import purge_tombstones, purge_tombstones_once
from src.message.schemas import MessageEdit
from src.message.service import MessageService
from src.utils.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from tests.service_db import run, side_effects, world


async def post(w, channel_id, sender, content="hello", image_key=None, created_at=None) -> str:
    message_id = generate_id()
    async with w.session() as db:
        seq = (await allocate_seqs(db, [channel_id]))[str(channel_id)][0]
        db.add(
            Message(
                id=message_id,
                content=content,
                sender_id=sender.id,
                channel_id=channel_id,
                seq=seq,
                change_seq=seq,
                **({"created_at": created_at} if created_at else {}),
            )
        )
        await db.flush()
        if image_key:
            db.add(
                Attachment(
                    uploader_id=sender.id,
                    message_id=message_id,
                    key=image_key,
                    content_type="image/webp",
                    size_bytes=1,
                    width=1,
                    height=1,
                )
            )
        await db.commit()
    return message_id


async def exists(w, message_id) -> bool:
    """Visible, that is: a deleted message stays as a tombstone."""
    deleted = await w.scalar(select(Message.deleted_at).where(Message.id == message_id))
    row = await w.scalar(select(Message.id).where(Message.id == message_id))
    return row is not None and deleted is None


async def head(w, channel_id) -> int:
    return await w.scalar(select(Channel.last_seq).where(Channel.id == channel_id))


async def guild_text(w):
    names = ("owner", "admin", "mod", "mem", "mem2", "out")
    p = {n: await w.user(n) for n in names}
    guild_id = await w.guild(p["owner"])
    await w.member(guild_id, p["admin"], GuildMemberRole.ADMIN)
    await w.member(guild_id, p["mod"], GuildMemberRole.MODERATOR)
    await w.member(guild_id, p["mem"])
    await w.member(guild_id, p["mem2"])
    text = next(
        str(c.id) for c in await w.guild_channels(guild_id) if c.type == ChannelType.GUILD_TEXT
    )
    return guild_id, text, p


def test_history_is_for_members_only(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            await post(w, text, p["mem"])
            with pytest.raises(NotFoundException):
                await w.call(MessageService, "get_message_page", p["out"], text)
            with pytest.raises(NotFoundException):
                await w.call(MessageService, "get_changes", p["out"], text, after=0)
            history = await w.call(MessageService, "get_message_page", p["mem2"], text)
            assert [m.content for m in history.messages] == ["hello"]

    run(scenario())


async def walk(w, user, channel_id, limit):
    """Every page from newest to oldest; returns (contents oldest first, pages)."""
    pages, cursor = [], None
    while True:
        page = await w.call(
            MessageService, "get_message_page", user, channel_id, before=cursor, limit=limit
        )
        pages.append([m.content for m in page.messages])
        cursor = page.next_cursor
        if cursor is None:
            break
        assert len(pages) < 100, "pagination did not terminate"
    contents = [c for page in reversed(pages) for c in page]
    return contents, pages


def test_history_pages_cover_the_channel_exactly_once(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            start = datetime(2026, 1, 1, tzinfo=UTC)
            for i in range(120):
                await post(
                    w, text, p["mem"], content=f"m{i:03}", created_at=start + timedelta(seconds=i)
                )

            contents, pages = await walk(w, p["mem2"], text, limit=50)
            assert [len(page) for page in pages] == [50, 50, 20]
            # Each page oldest first, newest page first, nothing lost or repeated
            assert pages[0][0] == "m070" and pages[0][-1] == "m119"
            assert contents == [f"m{i:03}" for i in range(120)]

    run(scenario())


def test_messages_stamped_at_the_same_instant_are_neither_lost_nor_repeated(side_effects):
    # A batch insert can give several rows one timestamp. Pages are cut on
    # `seq`, which never ties; a cut on the timestamp alone would skip or
    # repeat a row at a boundary inside the tie.
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            same = datetime(2026, 1, 1, tzinfo=UTC)
            for i in range(7):
                await post(w, text, p["mem"], content=f"t{i}", created_at=same)

            contents, _ = await walk(w, p["mem2"], text, limit=2)
            assert sorted(contents) == [f"t{i}" for i in range(7)]
            assert len(contents) == 7

    run(scenario())


def test_a_new_message_does_not_shift_the_next_page(side_effects):
    # The reason for a keyset and not OFFSET: with an offset, the message posted
    # between the two requests would push "c" onto the second page as well.
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            start = datetime(2026, 1, 1, tzinfo=UTC)
            for i, content in enumerate("abcdef"):
                await post(
                    w, text, p["mem"], content=content, created_at=start + timedelta(seconds=i)
                )

            first = await w.call(MessageService, "get_message_page", p["mem2"], text, limit=3)
            assert [m.content for m in first.messages] == ["d", "e", "f"]
            await post(w, text, p["mem"], content="new", created_at=start + timedelta(hours=1))
            second = await w.call(
                MessageService,
                "get_message_page",
                p["mem2"],
                text,
                before=first.next_cursor,
                limit=3,
            )
            assert [m.content for m in second.messages] == ["a", "b", "c"]
            assert second.next_cursor is None

    run(scenario())


def test_history_pages_are_for_members_only_and_cursors_are_checked(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            await post(w, text, p["mem"])
            with pytest.raises(NotFoundException):
                await w.call(MessageService, "get_message_page", p["out"], text)
            with pytest.raises(BadRequestException):
                await w.call(
                    MessageService, "get_message_page", p["mem2"], text, before="not-a-cursor"
                )
            empty = await w.call(
                MessageService, "get_message_page", p["mem2"], text, before=None, limit=1000
            )
            assert [m.content for m in empty.messages] == ["hello"]
            assert empty.next_cursor is None

    run(scenario())


@pytest.mark.parametrize("editor", ["mem2", "mod", "admin", "owner"])
def test_nobody_edits_someone_elses_message(side_effects, editor):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            message_id = await post(w, text, p["mem"])
            with pytest.raises(ForbiddenException):
                await w.call(
                    MessageService,
                    "edit_message",
                    p[editor],
                    message_id,
                    MessageEdit(content="put words"),
                )
            row = await w.scalar(select(Message.content).where(Message.id == message_id))
            assert row == "hello"

    run(scenario())


def test_a_non_member_is_told_the_message_does_not_exist(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            message_id = await post(w, text, p["mem"])
            for method, args in (
                ("edit_message", (MessageEdit(content="x"),)),
                ("delete_message", ()),
            ):
                with pytest.raises(NotFoundException) as refused:
                    await w.call(MessageService, method, p["out"], message_id, *args)
                with pytest.raises(NotFoundException) as missing:
                    await w.call(MessageService, method, p["out"], generate_id(), *args)
                assert refused.value.status_code == missing.value.status_code
                # L5 (authz review 12-09): the text differed too, which told a
                # non-member the id existed ("not a member of this channel")
                assert refused.value.detail == missing.value.detail == "Message not found"
            assert await exists(w, message_id)

    run(scenario())


def test_the_message_lock_includes_the_membership_check():
    """A non-member never takes the row lock: membership is in the locking
    statement itself, not a check after it (authz review 12-09, L5)."""
    from sqlalchemy.dialects import postgresql
    from src.auth.utils import CurrentUser

    class FakeResult:
        def __init__(self, value):
            self.value = value

        def scalar_one_or_none(self):
            return self.value

    class FakeDb:
        def __init__(self):
            self.statements = []

        async def execute(self, statement):
            self.statements.append(statement)
            return FakeResult("channel" if len(self.statements) == 2 else None)

    db = FakeDb()
    service = MessageService(db=db)
    user = CurrentUser(id="00000000-0000-4000-8000-000000000001", name="u", email="u@example.test")
    with pytest.raises(NotFoundException, match="Message not found"):
        run(service._visible_message(user, "00000000-0000-4000-8000-000000000002"))
    guild, parent, child = db.statements
    sql = str(guild.compile(dialect=postgresql.dialect()))
    assert "channel_members" in sql
    assert sql.endswith("FOR SHARE OF guilds")
    first = str(parent.compile(dialect=postgresql.dialect()))
    assert "channel_members" in first
    assert first.endswith("FOR NO KEY UPDATE OF channels")
    sql = str(child.compile(dialect=postgresql.dialect()))
    assert "channel_members" in sql
    assert sql.rstrip().endswith("FOR UPDATE OF messages")


def test_the_author_edits_and_the_edit_is_stamped_and_published(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            message_id = await post(w, text, p["mem"])
            response = await w.call(
                MessageService, "edit_message", p["mem"], message_id, MessageEdit(content="fixed")
            )
            assert response.content == "fixed"
            assert response.edited_at is not None
            assert (
                side_effects.events and side_effects.events[-1].metadata["message_id"] == message_id
            )

    run(scenario())


def test_an_edit_cannot_empty_a_text_message_but_can_strip_a_caption(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            plain = await post(w, text, p["mem"])
            with pytest.raises(BadRequestException):
                await w.call(
                    MessageService, "edit_message", p["mem"], plain, MessageEdit(content="   ")
                )
            captioned = await post(w, text, p["mem"], "look", image_key="k/1.webp")
            response = await w.call(
                MessageService, "edit_message", p["mem"], captioned, MessageEdit(content="")
            )
            assert response.content == "" and len(response.attachments) == 1

    run(scenario())


@pytest.mark.parametrize(
    "author, deleter, allowed",
    [
        ("mem", "mem", True),  # your own, whatever your role
        ("mem", "mem2", False),  # no MANAGE_MESSAGES
        ("mem", "mod", True),
        ("mod", "mod2", False),  # equals
        ("admin", "mod", False),
        ("owner", "admin", False),  # the owner's row says ADMIN
        ("admin", "owner", True),
    ],
)
def test_deleting_someone_elses_guild_message_follows_rank(side_effects, author, deleter, allowed):
    async def scenario():
        async with world() as w:
            guild_id, text, p = await guild_text(w)
            p["mod2"] = await w.user("mod2")
            await w.member(guild_id, p["mod2"], GuildMemberRole.MODERATOR)
            message_id = await post(w, text, p[author])
            call = w.call(MessageService, "delete_message", p[deleter], message_id)
            if allowed:
                await call
            else:
                with pytest.raises(ForbiddenException):
                    await call
            assert await exists(w, message_id) is not allowed

    run(scenario())


def test_a_departed_authors_messages_can_be_tidied_by_a_moderator(side_effects):
    async def scenario():
        async with world() as w:
            guild_id, text, p = await guild_text(w)
            message_id = await post(w, text, p["admin"])
            from src.guild.service import GuildService

            await w.call(GuildService, "leave_guild", p["admin"], guild_id)
            await w.call(MessageService, "delete_message", p["mod"], message_id)
            assert not await exists(w, message_id)

    run(scenario())


def test_deleting_takes_the_images_with_it(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            message_id = await post(w, text, p["mem"], image_key="attachments/a.webp")
            await w.call(MessageService, "delete_message", p["mod"], message_id)
            assert side_effects.deleted_keys == ["attachments/a.webp"]
            assert await w.scalars(select(Attachment.id)) == []

    run(scenario())


def test_failed_message_image_delete_is_reserved_for_retry(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            key = "attachments/a.webp"
            message_id = await post(w, text, p["mem"], image_key=key)
            with patch.object(side_effects, "delete", side_effect=OSError()):
                await w.call(MessageService, "delete_message", p["mod"], message_id)

            row = await w.scalar(select(Attachment))
            assert row.message_id is None and row.position == PENDING_DELETE
            assert row.key == key
            assert await w.call(MediaService, "sweep_orphans") == 1
            assert side_effects.deleted_keys == [key]
            assert await w.scalars(select(Attachment.id)) == []

    run(scenario())


def test_a_cleanup_error_does_not_fail_a_finished_delete(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            message_id = await post(w, text, p["mem"], image_key="attachments/a.webp")
            with patch.object(MediaService, "delete_reserved", side_effect=RuntimeError):
                await w.call(MessageService, "delete_message", p["mem"], message_id)
            message = await w.scalar(select(Message))
            assert message.deleted_at is not None
            row = await w.scalar(select(Attachment))
            assert row.message_id is None and row.position == PENDING_DELETE

    run(scenario())


@pytest.mark.parametrize("kind", [ChannelType.DM, ChannelType.GROUP_DM])
def test_in_a_dm_only_the_author_deletes(side_effects, kind):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            members = (a, b, c) if kind == ChannelType.GROUP_DM else (a, b)
            channel_id = await w.channel(kind, *members)
            message_id = await post(w, channel_id, b)
            # `a` owns the group DM, which still grants nothing over b's words
            with pytest.raises(ForbiddenException):
                await w.call(MessageService, "delete_message", a, message_id)
            await w.call(MessageService, "delete_message", b, message_id)
            assert not await exists(w, message_id)

    run(scenario())


def test_deleting_leaves_a_tombstone_out_of_history(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            gone = await post(w, text, p["mem"], content="gone")
            await post(w, text, p["mem"], content="stays")
            await w.call(MessageService, "delete_message", p["mem"], gone)

            assert await w.scalar(select(Message.deleted_at).where(Message.id == gone))
            assert await w.scalar(select(Message.content).where(Message.id == gone)) == ""
            page = await w.call(MessageService, "get_message_page", p["mem2"], text)
            assert [m.content for m in page.messages] == ["stays"]
            # And it cannot be brought back
            for method, args in (
                ("edit_message", (MessageEdit(content="back"),)),
                ("delete_message", ()),
            ):
                with pytest.raises(NotFoundException):
                    await w.call(MessageService, method, p["mem"], gone, *args)

    run(scenario())


def test_edits_and_deletes_take_the_next_number_and_say_so(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            a = await post(w, text, p["mem"], content="a")
            b = await post(w, text, p["mem"], content="b")
            start = await head(w, text)

            edited = await w.call(
                MessageService, "edit_message", p["mem"], a, MessageEdit(content="a2")
            )
            assert (edited.seq, edited.change_seq) == (start - 1, start + 1)
            assert side_effects.events[-1].metadata["change_seq"] == start + 1
            assert side_effects.events[-1].metadata["seq"] == start - 1

            await w.call(MessageService, "delete_message", p["mem"], b)
            assert side_effects.events[-1].metadata["change_seq"] == start + 2
            assert await head(w, text) == start + 2

    run(scenario())


def test_the_change_feed_catches_up_exactly(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            old = await post(w, text, p["mem"], content="old")
            cursor = await head(w, text)

            a = await post(w, text, p["mem"], content="a")
            b = await post(w, text, p["mem"], content="b")
            await w.call(MessageService, "edit_message", p["mem"], a, MessageEdit(content="a2"))
            await w.call(MessageService, "edit_message", p["mem"], a, MessageEdit(content="a3"))
            await w.call(MessageService, "delete_message", p["mem"], old)

            feed = await w.call(MessageService, "get_changes", p["mem2"], text, after=cursor)
            # One row per message, at its latest change, in the order of those
            assert [(m.id, m.content) for m in feed.changes] == [(b, "b"), (a, "a3"), (old, "")]
            assert feed.changes[-1].deleted_at is not None
            assert feed.cursor == await head(w, text) and not feed.has_more and not feed.reload

            # The same, a row at a time, ends at the same place
            walked, after = [], cursor
            while True:
                page = await w.call(
                    MessageService, "get_changes", p["mem2"], text, after=after, limit=1
                )
                walked += [m.id for m in page.changes]
                after = page.cursor
                if not page.has_more:
                    break
            assert walked == [b, a, old] and after == feed.cursor

            empty = await w.call(MessageService, "get_changes", p["mem2"], text, after=feed.cursor)
            assert empty.changes == [] and empty.cursor == feed.cursor

            ahead = await w.call(
                MessageService, "get_changes", p["mem2"], text, after=feed.cursor + 1
            )
            assert ahead.reload and ahead.cursor == feed.cursor

    run(scenario())


def test_page_cursors_name_a_position_and_refuse_anything_else(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            for i in range(3):
                await post(w, text, p["mem"], content=f"m{i}")
            page = await w.call(
                MessageService, "get_message_page", p["mem2"], text, before=encode_cursor(3)
            )
            assert [m.content for m in page.messages] == ["m0", "m1"]
            legacy = "eyJ0IjoiMjAyNi0wMS0wMVQwMDowMDowMCswMDowMCIsImkiOiJ4In0"
            for bad in (encode_cursor(0), "eyJzIjp0cnVlfQ", "eyJzIjoiMyJ9", legacy, "W10"):
                with pytest.raises(BadRequestException):
                    await w.call(MessageService, "get_message_page", p["mem2"], text, before=bad)

    run(scenario())


def test_a_deleted_message_is_no_longer_unread_or_the_last_activity(side_effects):
    # Hard deletes did this by removing the row. A tombstone stays, so every
    # count over messages has to leave it out.
    from libs.db import conversations
    from src.channel.repository import ChannelRepository

    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            earlier = datetime(2026, 1, 1, tzinfo=UTC)
            await post(w, text, p["mem"], content="kept", created_at=earlier)
            gone = await post(w, text, p["mem"], content="gone")

            async def state():
                async with w.session() as db:
                    rows = await conversations.get_read_states(db, p["mem2"].id)
                    # After "kept", the first message in the channel
                    count = await ChannelRepository.count_unread(db, p["mem2"].id, text, 1)
                row = next(r for r in rows if r["channel_id"] == str(text))
                return row["unread_count"], row["last_message_at"], count

            before = await state()
            await w.call(MessageService, "delete_message", p["mem"], gone)
            unread, last, count = await state()
            assert unread == before[0] - 1 and count == before[2] - 1 == 0
            assert last.replace(tzinfo=UTC) == earlier

    run(scenario())


def test_an_edit_between_the_two_reads_is_not_left_out_of_the_feed(side_effects, monkeypatch):
    """The client missed `new`. Someone edits it after the counter is read and
    before the rows are: it must be in this feed, because a cursor past the
    number it was created under makes the client take it for older history."""
    from libs.db import changes

    read_head = changes.channel_head

    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            await post(w, text, p["mem"], content="held")
            cursor = await head(w, text)
            new = await post(w, text, p["mem"], content="new")

            async def head_then_edit(db, channel_id):
                counter = await read_head(db, channel_id)
                monkeypatch.setattr(changes, "channel_head", read_head)
                await w.call(
                    MessageService, "edit_message", p["mem"], new, MessageEdit(content="edited")
                )
                return counter

            monkeypatch.setattr(changes, "channel_head", head_then_edit)
            feed = await w.call(MessageService, "get_changes", p["mem2"], text, after=cursor)
            assert [(m.id, m.content) for m in feed.changes] == [(new, "edited")]
            assert feed.cursor == feed.changes[-1].change_seq == await head(w, text)

    run(scenario())


def test_a_page_says_which_change_it_is_current_to(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            a = await post(w, text, p["mem"], content="a")
            await post(w, text, p["mem"], content="b")
            await w.call(MessageService, "edit_message", p["mem"], a, MessageEdit(content="a2"))
            page = await w.call(MessageService, "get_message_page", p["mem2"], text)
            # The edit took the newest number and belongs to no message's seq
            assert page.head == await head(w, text) == max(m.change_seq for m in page.messages)
            assert page.head > max(m.seq for m in page.messages)

    run(scenario())


def test_cursor_with_invalid_base64_characters_is_a_bad_request():
    from src.message.cursor import decode_cursor

    with pytest.raises(BadRequestException):
        decode_cursor(encode_cursor(3) + "!!!!")


def test_a_cursor_past_the_bigint_range_is_a_bad_request():
    """Postgres' driver refuses a bind past int64, which surfaced as a 500."""
    from src.message.cursor import MAX_SEQ, decode_cursor

    assert decode_cursor(encode_cursor(MAX_SEQ)) == MAX_SEQ
    for seq in (MAX_SEQ + 1, 10**20, 0, -1):
        with pytest.raises(BadRequestException):
            decode_cursor(encode_cursor(seq))


def test_the_purge_drops_old_tombstones_and_older_cursors_reload(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            old = await post(w, text, p["mem"], content="old")
            recent = await post(w, text, p["mem"], content="recent")
            kept = await post(w, text, p["mem"], content="kept")
            before_deletes = await head(w, text)
            await w.call(MessageService, "delete_message", p["mem"], old)
            await w.call(MessageService, "delete_message", p["mem"], recent)

            # Only `old` was deleted long enough ago
            async with w.session() as db:
                await db.execute(
                    update(Message)
                    .where(Message.id == old)
                    .values(deleted_at=datetime.now(UTC) - timedelta(days=8))
                )
                await db.commit()
            old_change = await w.scalar(select(Message.change_seq).where(Message.id == old))

            assert await purge_tombstones(w.sessions) == 1
            assert await w.scalar(select(Message.id).where(Message.id == old)) is None
            assert await w.scalar(select(Message.id).where(Message.id == recent)) is not None
            assert await exists(w, kept)
            assert (
                await w.scalar(select(Channel.purged_seq).where(Channel.id == text)) == old_change
            )

            # A cursor from before the purged delete cannot be caught up from
            stale = await w.call(
                MessageService, "get_changes", p["mem2"], text, after=before_deletes
            )
            assert stale.reload and stale.changes == [] and stale.cursor == await head(w, text)

            # One at or past it still can, and still learns of the newer delete
            fresh = await w.call(MessageService, "get_changes", p["mem2"], text, after=old_change)
            assert not fresh.reload and [m.id for m in fresh.changes] == [recent]

            # Nothing left old enough: a second run is a no-op
            assert await purge_tombstones(w.sessions) == 0

    run(scenario())


def test_the_purge_works_in_batches_and_never_lowers_the_mark(side_effects):
    async def scenario():
        async with world() as w:
            _, text, p = await guild_text(w)
            ids = [await post(w, text, p["mem"], content=str(i)) for i in range(3)]
            for message_id in ids:
                await w.call(MessageService, "delete_message", p["mem"], message_id)
            cutoff = datetime.now(UTC) + timedelta(seconds=1)

            async with w.session() as db:
                assert await purge_tombstones_once(db, cutoff, limit=2) == 2
            async with w.session() as db:
                assert await purge_tombstones_once(db, cutoff, limit=2) == 1
            assert await w.scalar(select(Message.id).where(Message.channel_id == text)) is None
            assert await w.scalar(
                select(Channel.purged_seq).where(Channel.id == text)
            ) == await head(w, text)

    run(scenario())
