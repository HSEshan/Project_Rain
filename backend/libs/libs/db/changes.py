"""A channel's messages as a client sees them, and what changed after a number.

Two services answer "what did I miss": rest_api at `GET /channels/{id}/changes`,
and ws_gateway when a reconnecting client resumes. The client applies either the
same way, so there is one copy. Neither checks membership here: callers do.
"""

from collections import defaultdict
from datetime import datetime
from typing import Optional, Sequence

from libs.db.models import Attachment, Channel, Message
from libs.media import media_url
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only


class AttachmentResponse(BaseModel):
    """One image, as a message or the uploader sees it.

    Carries a URL and never the key. The key is an implementation detail of
    whichever storage backend is running; the URL is the only thing a client
    can use, and it is the same shape on every backend.
    """

    id: str
    url: str
    content_type: str
    width: int
    height: int
    size_bytes: int

    @classmethod
    def from_row(cls, row: Attachment) -> "AttachmentResponse":
        return cls(
            id=str(row.id),
            url=media_url(row.key),
            content_type=row.content_type,
            width=row.width,
            height=row.height,
            size_bytes=row.size_bytes,
        )


class MessageResponse(BaseModel):
    """A message in a channel's history, with its images in composed order.

    Same shape the gateway delivers live (`metadata.attachments` on a message
    event carries these objects), so the client builds one `Message` from
    either source.
    """

    id: str
    content: str
    sender_id: str
    channel_id: str
    created_at: datetime
    # Position in the channel, and the number of this row's latest change
    # (equal on a message never edited). See `libs.db.sequence`.
    seq: int
    change_seq: int
    edited_at: Optional[datetime] = None
    # Set only in the change feed: history leaves deleted messages out. A
    # deleted message has no text and no images.
    deleted_at: Optional[datetime] = None
    attachments: list[AttachmentResponse] = []

    @field_validator("id", "sender_id", "channel_id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value)


class ChangeFeed(BaseModel):
    """Every message created, edited or deleted in a channel after a number.

    `changes` is in the order they happened, each row as it is now: a message
    edited twice appears once, at its latest number. Apply them, then ask again
    with `after=cursor` until `has_more` is false. `cursor` may be ahead of the
    last change listed, because numbers a later change superseded belong to no
    row any more; it is still the right place to continue from.

    `reload` means this cursor cannot be caught up from: drop what is held for
    the channel and load its newest page again. That is a cursor ahead of the
    channel, which no number this channel gave out can be, or one older than
    the tombstones it still keeps (`src/message/purge.py`).
    """

    changes: list[MessageResponse]
    cursor: int
    has_more: bool
    reload: bool = False


async def read_changes(
    db: AsyncSession, channel_id: str, after: int, limit: int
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
    head = await channel_head(db, channel_id)
    if after > head:
        return ChangeFeed(changes=[], cursor=head, has_more=False, reload=True)

    result = await db.execute(
        select(Message)
        .where(Message.channel_id == channel_id, Message.change_seq > after)
        .order_by(Message.change_seq)
        .limit(limit + 1)
    )
    rows = list(result.scalars().all())

    # After the rows, not with the head: a purge commits its deletes and
    # its `purged_seq` together, so if it landed between the two reads
    # above and took rows this feed should have listed, this read sees it.
    if after < await _purged(db, channel_id):
        return ChangeFeed(changes=[], cursor=head, has_more=False, reload=True)

    has_more = len(rows) > limit
    rows = rows[:limit]
    return ChangeFeed(
        changes=await message_responses(db, rows),
        # The counter is older than the rows, so either may be the higher
        cursor=rows[-1].change_seq
        if has_more
        else max([head, *(row.change_seq for row in rows)]),
        has_more=has_more,
    )


async def channel_head(db: AsyncSession, channel_id: str) -> int:
    """The channel's newest change number."""
    result = await db.execute(select(Channel.last_seq).where(Channel.id == channel_id))
    return result.scalar_one()


async def _purged(db: AsyncSession, channel_id: str) -> int:
    """The newest change number whose tombstone may already be gone."""
    result = await db.execute(
        select(Channel.purged_seq).where(Channel.id == channel_id)
    )
    return result.scalar_one()


async def message_responses(
    db: AsyncSession, messages: Sequence[Message]
) -> list[MessageResponse]:
    """Messages as the client sees them, each with its images in order."""
    # One query for every attachment in the page rather than one per
    # message. Most messages have none, so this is usually an empty result.
    by_message: dict[str, list[AttachmentResponse]] = defaultdict(list)
    if messages:
        attachments = await db.execute(
            select(Attachment)
            .options(
                load_only(
                    Attachment.id,
                    Attachment.message_id,
                    Attachment.key,
                    Attachment.content_type,
                    Attachment.width,
                    Attachment.height,
                    Attachment.size_bytes,
                )
            )
            .where(Attachment.message_id.in_([m.id for m in messages]))
            .order_by(Attachment.position)
        )
        for row in attachments.scalars().all():
            by_message[str(row.message_id)].append(AttachmentResponse.from_row(row))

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
