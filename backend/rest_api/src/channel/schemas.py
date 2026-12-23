from typing import Annotated, Optional

from libs.db import DIRECT_CHANNEL_TYPES, MAX_GROUP_DM_MEMBERS, ChannelType
from pydantic import AfterValidator, BaseModel, Field, field_validator
from src.utils.ids import Id

MemberId = Annotated[Id, AfterValidator(str.lower)]


class DMChannelCreate(BaseModel):
    user_id: MemberId
    user_id2: MemberId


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

    user_ids: list[MemberId] = Field(min_length=2, max_length=MAX_GROUP_DM_MEMBERS - 1)
    name: Optional[str] = Field(default=None, max_length=80)

    @field_validator("user_ids")
    @classmethod
    def no_duplicates(cls, user_ids: list[str]) -> list[str]:
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("Duplicate user in the group")
        return user_ids


class GroupDMMemberAdd(BaseModel):
    user_id: MemberId


class GroupDMUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)


class ChannelMemberResponse(BaseModel):
    user_id: str
    username: str
    is_owner: bool


class ChannelMembers(BaseModel):
    channel_id: str
    members: list[ChannelMemberResponse]


class MarkRead(BaseModel):
    """`seq` is the newest message the client has shown. Omitted, everything.

    Read up to what was seen rather than up to the moment of the request, so a
    message that lands while this is in flight stays unread.
    """

    # `last_read_seq` is a BIGINT: past that the driver refuses the value, a 500.
    seq: Optional[int] = Field(default=None, ge=0, le=2**63 - 1)
