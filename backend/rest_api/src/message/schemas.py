from datetime import datetime
from typing import Optional

from libs.db import MAX_MESSAGE_LENGTH
from pydantic import BaseModel, field_validator
from src.media.schemas import AttachmentResponse


class MessageEdit(BaseModel):
    content: str

    @field_validator("content")
    @classmethod
    def _clean(cls, value: str) -> str:
        # The socket's rules, see `build_client_event`: a NUL cannot be stored
        value = value.replace("\x00", "")
        if len(value) > MAX_MESSAGE_LENGTH:
            raise ValueError(
                f"Messages can be up to {MAX_MESSAGE_LENGTH} characters"
            )
        return value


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


class MessagePage(BaseModel):
    """One page of a channel's history, oldest first.

    `next_cursor` fetches the page before this one, and is null once this page
    reaches the start of the channel. It is opaque: pass it back as `before`.

    `head` is the channel's newest change number, read before the messages:
    every change up to it is reflected in them, so a client that loads the
    newest page can follow the channel from `head` on, live and through
    `GET /channels/{id}/changes`.
    """

    messages: list[MessageResponse]
    next_cursor: Optional[str] = None
    head: int


class ChangeFeed(BaseModel):
    """Every message created, edited or deleted in a channel after a number.

    `changes` is in the order they happened, each row as it is now: a message
    edited twice appears once, at its latest number. Apply them, then ask again
    with `after=cursor` until `has_more` is false. `cursor` may be ahead of the
    last change listed, because numbers a later change superseded belong to no
    row any more; it is still the right place to continue from.

    `reload` means this cursor cannot be caught up from: drop what is held for
    the channel and load its newest page again. Today that is a cursor ahead of
    the channel, which no number this channel gave out can be; the tombstone
    purge (Phase 26 A6) will add cursors older than what it keeps.
    """

    changes: list[MessageResponse]
    cursor: int
    has_more: bool
    reload: bool = False
