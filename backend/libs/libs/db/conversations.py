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
from sqlalchemy import and_, bindparam, func, select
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


# Built once. Everyone who connects runs all three, and building them again each
# time cost the gateway more than running them.
_USER_ID = bindparam("user_id")
_OWN_CHANNEL_IDS = select(ChannelMember.channel_id).where(ChannelMember.user_id == _USER_ID)

# Oldest first. Without an order every message could move its channel in the list
_USER_CHANNELS = (
    select(Channel)
    .where(Channel.id.in_(_OWN_CHANNEL_IDS))
    .order_by(Channel.created_at, Channel.id)
)

# One statement so a post or mark-read cannot commit between the
# newest message, read position and unread count. The newest and the unread are
# looked up per channel, from the end of the (channel_id, seq) index: joining
# the messages instead read every channel's whole history on each connect.
_VISIBLE = and_(
    Message.channel_id == ChannelMember.channel_id,
    Message.deleted_at.is_(None),
)
_POSITIONS = (
    select(
        ChannelMember.channel_id,
        ChannelMember.last_read_seq,
        select(func.max(Message.seq)).where(_VISIBLE).scalar_subquery().label("newest"),
        select(func.count())
        .select_from(Message)
        .where(
            _VISIBLE,
            Message.sender_id != _USER_ID,
            Message.seq > ChannelMember.last_read_seq,
        )
        .scalar_subquery()
        .label("unread"),
    )
    .where(ChannelMember.user_id == _USER_ID)
    .subquery()
)
_READ_STATES = select(_POSITIONS, Message.created_at).outerjoin(
    Message,
    and_(
        Message.channel_id == _POSITIONS.c.channel_id,
        Message.seq == _POSITIONS.c.newest,
    ),
)

_PARTICIPANTS = select(ChannelMember.channel_id, ChannelMember.user_id).where(
    ChannelMember.channel_id.in_(bindparam("channel_ids", expanding=True)),
    ChannelMember.channel_id.in_(_OWN_CHANNEL_IDS),
    ChannelMember.user_id != _USER_ID,
)


async def get_user_channels(db: AsyncSession, user_id: str) -> list[Channel]:
    channels = await db.execute(_USER_CHANNELS, {"user_id": user_id})
    return channels.scalars().all()


async def get_read_states(db: AsyncSession, user_id: str) -> list[dict]:
    """Read position, newest message and unread count for each of the
    user's channels, in one statement.
    """
    rows = await db.execute(_READ_STATES, {"user_id": user_id})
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
    participants = defaultdict(list)
    if channel_ids:
        rows = await db.execute(
            _PARTICIPANTS, {"user_id": current_user_id, "channel_ids": channel_ids}
        )
        for channel_id, user_id in rows:
            participants[channel_id].append(user_id)
    return participants
