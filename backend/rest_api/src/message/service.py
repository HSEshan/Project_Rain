from collections import defaultdict

import structlog
from fastapi import Depends
from datetime import datetime, timezone

from libs.db import Attachment, Channel, ChannelMember, Message, allocate_seqs
from libs.media import PENDING_DELETE
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.utils import CurrentUser
from src.channel.repository import ChannelRepository
from src.message.cursor import decode_cursor, encode_cursor
from src.database.core import get_db
from src.database.service import BaseService
from src.guild.permissions import GuildPermission, outranks
from src.guild.repository import GuildRepository
from src.media.schemas import AttachmentResponse
from src.media.service import MediaService
from src.message.schemas import (
    ChangeFeed,
    MessageEdit,
    MessagePage,
    MessageResponse,
)
from src.realtime import events
from src.realtime.publisher import realtime_publisher
from src.utils.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)


DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
# A change feed page can be larger: a client catching up after a sleep wants
# it done in few requests, and tombstones are small.
DEFAULT_CHANGES_SIZE = 100
MAX_CHANGES_SIZE = 500

logger = structlog.get_logger()


class MessageService(BaseService):
    async def get_message_page(
        self,
        user: CurrentUser,
        channel_id: str,
        before: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> MessagePage:
        """One page of history: up to `limit` messages before the cursor, or
        the newest ones when there is none. Returned oldest first. Deleted
        messages are left out.

        Keyset pagination on `seq`, not `OFFSET`. An offset counts rows from
        the newest end, so a message arriving between two page requests shifts
        every row by one and the next page repeats one; and `OFFSET 5000` reads
        and throws away 5000 rows. A position, `seq < cursor`, cannot be moved
        by a new message, and the `(channel_id, seq)` index makes every page
        cost the same.
        """
        await ChannelRepository.check_channel_member(self.db, user.id, channel_id)
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        # Before the rows, for the reason `get_changes` gives
        head = await self._head(channel_id)

        query = select(Message).where(
            Message.channel_id == channel_id, Message.deleted_at.is_(None)
        )
        if before is not None:
            query = query.where(Message.seq < decode_cursor(before))
        # Newest first so LIMIT keeps the right end, and one extra row to learn
        # whether anything older exists without a second query.
        result = await self.db.execute(
            query.order_by(Message.seq.desc()).limit(limit + 1)
        )
        rows = list(result.scalars().all())
        has_older = len(rows) > limit
        rows = rows[:limit]
        rows.reverse()

        return MessagePage(
            messages=await self._responses(rows),
            next_cursor=encode_cursor(rows[0].seq) if has_older else None,
            head=head,
        )

    async def get_changes(
        self,
        user: CurrentUser,
        channel_id: str,
        after: int,
        limit: int = DEFAULT_CHANGES_SIZE,
    ) -> ChangeFeed:
        """Every row whose latest change is numbered after `after`, in order,
        tombstones included. How a client that missed live events catches up
        exactly, rather than refetching a page and guessing what went.

        Two reads, in this order, and the order is what makes it correct. The
        counter is read first: every number up to it was committed together
        with its row, because a change and its number commit in one
        transaction. The rows are then read with no upper bound, so a row
        changed again in between is still listed, under its newer number, and
        the cursor follows the rows. Stopping at the counter left such a row
        out: the client's cursor then passed the number it was created under,
        and it took the row, when it did come, for history it had never loaded.
        """
        await ChannelRepository.check_channel_member(self.db, user.id, channel_id)
        limit = max(1, min(limit, MAX_CHANGES_SIZE))

        head = await self._head(channel_id)
        if after > head:
            return ChangeFeed(changes=[], cursor=head, has_more=False, reload=True)

        result = await self.db.execute(
            select(Message)
            .where(
                Message.channel_id == channel_id,
                Message.change_seq > after,
            )
            .order_by(Message.change_seq)
            .limit(limit + 1)
        )
        rows = list(result.scalars().all())

        # After the rows, not with the head: a purge commits its deletes and
        # its `purged_seq` together, so if it landed between the two reads
        # above and took rows this feed should have listed, this read sees it.
        if after < await self._purged(channel_id):
            return ChangeFeed(changes=[], cursor=head, has_more=False, reload=True)

        has_more = len(rows) > limit
        rows = rows[:limit]
        return ChangeFeed(
            changes=await self._responses(rows),
            # The counter is older than the rows, so either may be the higher
            cursor=rows[-1].change_seq if has_more else max([head, *(r.change_seq for r in rows)]),
            has_more=has_more,
        )

    async def _head(self, channel_id: str) -> int:
        """The channel's newest change number."""
        result = await self.db.execute(
            select(Channel.last_seq).where(Channel.id == channel_id)
        )
        return result.scalar_one()

    async def _purged(self, channel_id: str) -> int:
        """The newest change number whose tombstone may already be gone."""
        result = await self.db.execute(
            select(Channel.purged_seq).where(Channel.id == channel_id)
        )
        return result.scalar_one()

    async def _responses(self, messages) -> list[MessageResponse]:
        """Messages as the client sees them, each with its images in order."""
        # One query for every attachment in the page rather than one per
        # message. Most messages have none, so this is usually an empty result.
        by_message: dict[str, list[AttachmentResponse]] = defaultdict(list)
        if messages:
            attachments = await self.db.execute(
                select(Attachment)
                .where(Attachment.message_id.in_([m.id for m in messages]))
                .order_by(Attachment.position)
            )
            for row in attachments.scalars().all():
                by_message[str(row.message_id)].append(
                    AttachmentResponse.from_row(row)
                )

        return [
            MessageResponse(
                id=message.id,
                content=message.content,
                sender_id=message.sender_id,
                channel_id=message.channel_id,
                created_at=message.created_at,
                seq=message.seq,
                change_seq=message.change_seq,
                edited_at=message.edited_at,
                deleted_at=message.deleted_at,
                attachments=by_message.get(str(message.id), []),
            )
            for message in messages
        ]

    async def _visible_message(self, user: CurrentUser, message_id: str) -> Message:
        """The message, for a member of its channel, locked until the caller's
        transaction ends. Callers hold the transaction.

        404 either way for anyone else: whether a message exists is the channel's
        business, the same rule as the channel itself. 404 for a deleted one too.

        Locked because an edit and a delete of one message can race. Without it,
        an edit that read the row before the delete committed would then write
        its text onto the tombstone. With it, the second waits and then sees the
        row as the first left it.

        Membership is part of the locking statement, not a check after it: a
        non-member never locks the row, and a missing, deleted or someone
        else's message all read the same "Message not found" (authz review
        12-09, L5: the old two-step answer told a non-member the id existed).
        """
        visible = (
            Message.id == message_id,
            Message.channel_id.in_(
                select(ChannelMember.channel_id).where(ChannelMember.user_id == user.id)
            ),
        )
        # Teardown locks the channel before deleting its messages. Recheck
        # visibility after waiting, under a fresh READ COMMITTED snapshot.
        parent = await self.db.execute(
            select(Channel.id)
            .join(Message, Message.channel_id == Channel.id)
            .where(*visible)
            .with_for_update(of=Channel, key_share=True)
        )
        channel_id = parent.scalar_one_or_none()
        if channel_id is None:
            raise NotFoundException("Message not found")
        result = await self.db.execute(
            select(Message)
            .where(*visible, Message.channel_id == channel_id)
            .with_for_update(of=Message)
            .execution_options(populate_existing=True)
        )
        message = result.scalar_one_or_none()
        if not message or message.deleted_at is not None:
            raise NotFoundException("Message not found")
        return message

    async def _next_change_seq(self, message: Message) -> int:
        """Take the channel's next number for a change to `message`.

        The caller already holds the channel and message locks.
        """
        channel_id = str(message.channel_id)
        seqs = await allocate_seqs(self.db, [channel_id])
        return seqs[channel_id][0]

    async def edit_message(
        self, user: CurrentUser, message_id: str, edit: MessageEdit
    ) -> MessageResponse:
        async with self.db.begin():
            message = await self._visible_message(user, message_id)
            if str(message.sender_id) != str(user.id):
                raise ForbiddenException("You can only edit your own messages")

            attachments = await self.db.execute(
                select(Attachment)
                .where(Attachment.message_id == message.id)
                .order_by(Attachment.position)
            )
            attachments = attachments.scalars().all()
            # The rule at the socket: a message needs text or an image. Removing
            # the words from a captioned image is fine, emptying a text message
            # is what delete is for.
            if not edit.content.strip() and not attachments:
                raise BadRequestException("A message cannot be empty")

            message.content = edit.content
            message.edited_at = datetime.now(timezone.utc)
            message.change_seq = await self._next_change_seq(message)
            await self.db.flush()
            response = MessageResponse(
                id=message.id,
                content=message.content,
                sender_id=message.sender_id,
                channel_id=message.channel_id,
                created_at=message.created_at,
                seq=message.seq,
                change_seq=message.change_seq,
                edited_at=message.edited_at,
                attachments=[AttachmentResponse.from_row(row) for row in attachments],
            )

        await realtime_publisher.publish(
            events.message_edited(
                actor_id=user.id,
                channel_id=response.channel_id,
                message_id=response.id,
                text=response.content,
                edited_at=response.edited_at.isoformat(),
                seq=response.seq,
                change_seq=response.change_seq,
            )
        )
        return response

    async def delete_message(self, user: CurrentUser, message_id: str) -> None:
        """Delete the message's text and images, now, and leave a tombstone.

        The row stays, with no text, `deleted_at` set and a new `change_seq`,
        so a client catching up from an older number is told it went. History
        leaves it out. The tombstone purge (Phase 26 A6) removes it later.

        The images are not left to the sweep, as images under a deleted
        *channel* are. The sweep runs only once an hour,
        and someone deleting one message, a moderator above all, means that
        image and expects it gone. Its URL is public to anyone who has it.
        """
        async with self.db.begin():
            message = await self._visible_message(user, message_id)
            if str(message.sender_id) != str(user.id):
                await self._require_moderation(user, message)
            channel_id = str(message.channel_id)
            reserved = await self.db.execute(
                update(Attachment)
                .where(Attachment.message_id == message.id)
                .values(message_id=None, position=PENDING_DELETE)
                .returning(Attachment.id)
            )
            ids = [str(id_) for id_ in reserved.scalars()]
            message.content = ""
            message.deleted_at = datetime.now(timezone.utc)
            message.change_seq = await self._next_change_seq(message)
            seq, change_seq = message.seq, message.change_seq

        try:
            await MediaService(self.db).delete_reserved(ids)
        except Exception:
            # The message is already gone, so tell everyone regardless. The rows
            # stay reserved and the hourly sweep tries the files again.
            logger.exception("Failed to delete message images", channel_id=channel_id)
        await realtime_publisher.publish(
            events.message_deleted(
                actor_id=user.id,
                channel_id=channel_id,
                message_id=message_id,
                seq=seq,
                change_seq=change_seq,
            )
        )

    async def _require_moderation(self, user: CurrentUser, message: Message) -> None:
        """Someone else's message, in a guild, by someone who outranks its author.

        A DM or a group DM has no hierarchy to appeal to, so there it is your own or
        nothing. An author who has left the guild has no standing, so anyone with
        the permission can tidy up after them.
        """
        channel = await self.db.execute(
            select(Channel.guild_id).where(Channel.id == message.channel_id)
        )
        guild_id = channel.scalar_one()
        if guild_id is None:
            raise ForbiddenException("You can only delete your own messages")
        guild_id = str(guild_id)

        actor = await GuildRepository.require_permission(
            self.db, guild_id, user.id, GuildPermission.MANAGE_MESSAGES
        )
        author = await GuildRepository.get_standing(
            self.db, guild_id, str(message.sender_id)
        )
        if author is not None and not outranks(actor, author):
            raise ForbiddenException(
                "You can only delete messages from people below you in this guild"
            )


def get_message_service(db: AsyncSession = Depends(get_db)) -> MessageService:
    return MessageService(db=db)
