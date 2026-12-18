from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, status
from libs.db.conversations import ChannelResponse, ReadState
from src.auth.utils import user_dependency
from src.channel.schemas import (
    ChannelMembers,
    DMChannelCreate,
    GroupDMCreate,
    GroupDMMemberAdd,
    GroupDMUpdate,
    GuildChannelCreate,
    MarkRead,
)
from src.channel.service import ChannelService, get_channel_service
from src.utils.ids import MAX_BULK_IDS, Id, PathId

router = APIRouter(prefix="/channels", tags=["channels"])


@router.get("/me", response_model=list[ChannelResponse], status_code=status.HTTP_200_OK)
async def get_user_channels(
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.get_user_channels(user)


@router.get(
    "/me/read-states",
    response_model=list[ReadState],
    status_code=status.HTTP_200_OK,
)
async def get_read_states(
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """Unread counts and last activity for every channel you are in."""
    return await channel_service.get_read_states(user)


@router.post(
    "/{channel_id}/read",
    response_model=ReadState,
    # Marking reads no messages, so the newest one is not in the answer
    response_model_exclude_unset=True,
    status_code=status.HTTP_200_OK,
)
async def mark_channel_read(
    # Typed, so a malformed id is a 422 rather than a database error
    channel_id: UUID,
    user: user_dependency,
    body: MarkRead | None = None,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """Mark a channel read up to message `seq`, or all of it. 404 if you are not in it."""
    return await channel_service.mark_read(
        user, str(channel_id), body or MarkRead()
    )


@router.post("/bulk/participants", status_code=status.HTTP_200_OK)
async def get_channel_participants(
    channel_ids: Annotated[list[Id], Body(max_length=MAX_BULK_IDS)],
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.get_channel_participants(user, channel_ids)


@router.post(
    "/dm", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED
)
async def create_dm_channel(
    channel_create: DMChannelCreate,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.create_dm_channel(user, channel_create)


@router.post(
    "/group", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED
)
async def create_group_dm(
    group_create: GroupDMCreate,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """A DM with more than two people. Everyone named must already be a friend."""
    return await channel_service.create_group_dm(user, group_create)


@router.post(
    "/guild/{guild_id}",
    response_model=ChannelResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_guild_channel(
    guild_id: PathId,
    channel_create: GuildChannelCreate,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.create_guild_channel(user, guild_id, channel_create)


@router.get(
    "/{channel_id}", response_model=ChannelResponse, status_code=status.HTTP_200_OK
)
async def get_channel_by_id(
    user: user_dependency,
    channel_id: PathId,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.get_channel_by_id(user, channel_id)


@router.get(
    "/{channel_id}/members",
    response_model=ChannelMembers,
    status_code=status.HTTP_200_OK,
)
async def get_channel_members(
    channel_id: PathId,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """The full roster, caller included. `/bulk/participants` excludes them."""
    return await channel_service.get_channel_members(user, channel_id)


@router.patch(
    "/{channel_id}", response_model=ChannelResponse, status_code=status.HTTP_200_OK
)
async def update_group_dm(
    channel_id: PathId,
    update: GroupDMUpdate,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """Rename a group DM. Any member may; there is no hierarchy in one."""
    return await channel_service.update_group_dm(user, channel_id, update)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_guild_channel(
    channel_id: PathId,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """Delete a guild channel and its messages. Admins and the owner."""
    await channel_service.delete_guild_channel(user, channel_id)


@router.post(
    "/{channel_id}/members",
    response_model=ChannelMembers,
    status_code=status.HTTP_201_CREATED,
)
async def add_group_dm_member(
    channel_id: PathId,
    member_add: GroupDMMemberAdd,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    return await channel_service.add_group_dm_member(user, channel_id, member_add)


@router.delete("/{channel_id}/members/me", status_code=status.HTTP_204_NO_CONTENT)
async def leave_group_dm(
    channel_id: PathId,
    user: user_dependency,
    channel_service: ChannelService = Depends(get_channel_service),
):
    """Leave a group. The last one out takes the channel with them."""
    await channel_service.leave_group_dm(user, channel_id)
