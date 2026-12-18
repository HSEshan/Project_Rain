"""What one user's conversation list is made of, and how each part is written out.

Two services answer this: rest_api when the client asks, and ws_gateway in the
`READY` frame it sends on connect. The client puts either into the same stores,
so there is one copy of the queries and of the shapes.
"""

from collections import defaultdict
from datetime import datetime
from typing import Optional

from libs.db.models import Channel, ChannelMember, ChannelType, Message
from pydantic import BaseModel, field_validator
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession


class ChannelResponse(BaseModel):
    """A channel as the client sees it.

    Declared rather than returning the ORM row, so that adding a column does
    not silently widen the API. `Channel` has nothing secret on it today, which
    is exactly the assumption that was wrong about `User`.
    """

    id: str
    name: Optional[str] = None
    type: ChannelType
    guild_id: Optional[str] = None
    description: Optional[str] = None
    owner_id: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}

    # UUID columns come back as `uuid.UUID`, which pydantic will not narrow to
    # `str` by itself. Same reason `UserResponse` carries one.
    @field_validator("id", "guild_id", "owner_id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value) if value is not None else None


class ReadState(BaseModel):
    """Where the caller is in one channel.

    Every message numbered at or below `last_read_seq` has been read.
    `unread_count` counts other people's messages after it, so your own
    messages never make a channel unread. `last_message_seq` and
    `last_message_at` are the newest visible message, anyone's (0 and null when
    there is none): the time orders the conversation list, and the number lets
    a client tell a message it has already counted from a new one.
    """

    channel_id: str
    last_read_seq: int
    last_message_seq: int = 0
    last_message_at: Optional[datetime] = None
    unread_count: int


async def get_user_channels(db: AsyncSession, user_id: str) -> list[Channel]:
    channel_members = await db.execute(
        select(ChannelMember.channel_id).where(ChannelMember.user_id == user_id)
    )
    channel_ids = channel_members.scalars().all()
    channels = await db.execute(select(Channel).where(Channel.id.in_(channel_ids)))
    return channels.scalars().all()


async def get_read_states(db: AsyncSession, user_id: str) -> list[dict]:
    """Read position, newest message and unread count for each of the
    user's channels. Grouped queries over `messages.channel_id`, which is
    indexed, rather than one per channel.
    """
    members = (
        await db.execute(
            select(
                ChannelMember.channel_id,
                ChannelMember.last_read_seq,
            ).where(ChannelMember.user_id == user_id)
        )
    ).all()
    if not members:
        return []
    channel_ids = [row[0] for row in members]

    newest_seq = (
        select(Message.channel_id, func.max(Message.seq).label("seq"))
        .where(Message.channel_id.in_(channel_ids), Message.deleted_at.is_(None))
        .group_by(Message.channel_id)
        .subquery()
    )
    newest = {
        channel_id: (seq, created_at)
        for channel_id, seq, created_at in (
            await db.execute(
                select(newest_seq.c.channel_id, newest_seq.c.seq, Message.created_at)
                .join(
                    Message,
                    and_(
                        Message.channel_id == newest_seq.c.channel_id,
                        Message.seq == newest_seq.c.seq,
                    ),
                )
            )
        ).all()
    }
    unread = dict(
        (
            await db.execute(
                select(Message.channel_id, func.count())
                .join(
                    ChannelMember,
                    and_(
                        ChannelMember.channel_id == Message.channel_id,
                        ChannelMember.user_id == user_id,
                    ),
                )
                .where(
                    Message.sender_id != user_id,
                    Message.seq > ChannelMember.last_read_seq,
                    Message.deleted_at.is_(None),
                )
                .group_by(Message.channel_id)
            )
        ).all()
    )
    return [
        {
            "channel_id": str(channel_id),
            "last_read_seq": read_seq,
            "last_message_seq": newest.get(channel_id, (0, None))[0],
            "last_message_at": newest.get(channel_id, (0, None))[1],
            "unread_count": unread.get(channel_id, 0),
        }
        for channel_id, read_seq in members
    ]


async def get_channel_participants(
    db: AsyncSession, current_user_id: str, channel_ids: list[str]
) -> dict[str, list[str]]:
    """Who else is in these channels, for the ones the caller is in.

    A channel the caller is not in is left out rather than refused: this is a
    bulk read, and "who is in that DM" is not theirs to learn. It used to
    answer for any channel id at all.
    """
    own_channels = select(ChannelMember.channel_id).where(
        ChannelMember.user_id == current_user_id
    )
    channel_members = await db.execute(
        select(ChannelMember).where(
            ChannelMember.channel_id.in_(channel_ids),
            ChannelMember.channel_id.in_(own_channels),
            ChannelMember.user_id != current_user_id,
        )
    )
    channel_members = channel_members.scalars().all()
    participants = defaultdict(list)
    for channel_member in channel_members:
        participants[channel_member.channel_id].append(channel_member.user_id)
    return participants
