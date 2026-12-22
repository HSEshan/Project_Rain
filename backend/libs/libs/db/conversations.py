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
    # One statement so a post or mark-read cannot commit between the
    # newest message, read position and unread count.
    states = (
        select(
            ChannelMember.channel_id,
            ChannelMember.last_read_seq,
            func.max(Message.seq).label("newest"),
            func.count(Message.seq).filter(
                Message.sender_id != user_id,
                Message.seq > ChannelMember.last_read_seq,
            ).label("unread"),
        )
        .outerjoin(
            Message,
            and_(
                Message.channel_id == ChannelMember.channel_id,
                Message.deleted_at.is_(None),
            ),
        )
        .where(ChannelMember.user_id == user_id)
        .group_by(ChannelMember.id, ChannelMember.channel_id, ChannelMember.last_read_seq)
        .subquery()
    )
    rows = await db.execute(
        select(states, Message.created_at).outerjoin(
            Message,
            and_(
                Message.channel_id == states.c.channel_id,
                Message.seq == states.c.newest,
            ),
        )
    )
    return [
        {
            "channel_id": str(row.channel_id),
            "last_read_seq": row.last_read_seq,
            "last_message_seq": row.newest or 0,
            "last_message_at": row.created_at,
            "unread_count": row.unread,
        }
        for row in rows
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
