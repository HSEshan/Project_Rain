from datetime import datetime, timezone
from typing import Optional

from libs.db import DIRECT_CHANNEL_TYPES, MAX_GROUP_DM_MEMBERS, ChannelType
from pydantic import BaseModel, Field, field_validator


class DMChannelCreate(BaseModel):
    user_id: str
    user_id2: str


class GuildChannelCreate(BaseModel):
    type: ChannelType
    name: str
    description: Optional[str] = None

    @field_validator("type")
    @classmethod
    def guild_types_only(cls, type: ChannelType) -> ChannelType:
        """A guild channel is text or voice, never a DM type.

        The group-DM routes authorise by channel type, so a guild channel
        created as `group_dm` let any member add a friend from outside the
        guild to it, and rename it (review finding L2, 2026-11-28).
        """
        if type in DIRECT_CHANNEL_TYPES:
            raise ValueError("A guild channel must be a text or voice channel")
        return type


class GroupDMCreate(BaseModel):
    """Everyone except the creator, who is added implicitly.

    At least two others, so a group DM is never just a DM wearing a different
    type. One other person is already a supported conversation and it has its
    own channel type, its own creation path and no member list to manage.
    """

    user_ids: list[str] = Field(min_length=2, max_length=MAX_GROUP_DM_MEMBERS - 1)
    name: Optional[str] = Field(default=None, max_length=80)

    @field_validator("user_ids")
    @classmethod
    def no_duplicates(cls, user_ids: list[str]) -> list[str]:
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("Duplicate user in the group")
        return user_ids


class GroupDMMemberAdd(BaseModel):
    user_id: str


class GroupDMUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)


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


class ChannelMemberResponse(BaseModel):
    user_id: str
    username: str
    is_owner: bool


class ChannelMembers(BaseModel):
    channel_id: str
    members: list[ChannelMemberResponse]


class ReadState(BaseModel):
    """Where the caller is in one channel.

    Every message numbered at or below `last_read_seq` has been read.
    `unread_count` counts other people's messages after it, so your own
    messages never make a channel unread. `last_message_seq` and
    `last_message_at` are the newest visible message, anyone's (0 and null when
    there is none): the time orders the conversation list, and the number lets
    a client tell a message it has already counted from a new one.

    `last_read_at` is the time-based position this replaced, kept for one
    deploy for clients from before it.
    """

    channel_id: str
    last_read_seq: int
    last_read_at: datetime
    last_message_seq: int = 0
    last_message_at: Optional[datetime] = None
    unread_count: int


class MarkRead(BaseModel):
    """`seq` is the newest message the client has shown. Omitted, everything.

    Read up to what was seen rather than up to the moment of the request, so a
    message that lands while this is in flight stays unread. `up_to`, a time,
    is the deprecated form and is translated to a number; `seq` wins if both
    are sent.
    """

    # `last_read_seq` is a BIGINT: past that the driver refuses the value, a 500.
    seq: Optional[int] = Field(default=None, ge=0, le=2**63 - 1)
    up_to: Optional[datetime] = None

    @field_validator("up_to")
    @classmethod
    def assume_utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        """A time without an offset is UTC. Comparing it with the server's
        aware clock would otherwise raise, a 500 for a malformed body.

        An aware time is converted to UTC here, because the driver does the
        same when it binds a timestamptz: at the edges of the calendar
        (`0001-01-01T00:00:00+14:00`) that shift leaves datetime's range and
        raised OverflowError, also a 500. Refused here, it is a 422."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            raise ValueError("up_to is out of range") from None
