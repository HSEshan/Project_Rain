from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from libs.db.changes import ChangeFeed, MessageResponse
from src.auth.utils import user_dependency
from src.core.rate_limit import MESSAGE_WRITE_USER, limit_user
from src.message.schemas import MessageEdit, MessagePage
from src.message.service import (
    DEFAULT_CHANGES_SIZE,
    DEFAULT_PAGE_SIZE,
    MAX_CHANGES_SIZE,
    MAX_PAGE_SIZE,
    MessageService,
    get_message_service,
)
from src.utils.ids import PathId

router = APIRouter(prefix="/messages", tags=["messages"])

# History and the change feed are sub-resources of the channel they belong to,
# so they live under /channels. Edit and delete stay under /messages, where a
# message is addressed by its own id.
channel_messages_router = APIRouter(prefix="/channels", tags=["messages"])


@channel_messages_router.get(
    "/{channel_id}/messages",
    response_model=MessagePage,
    status_code=status.HTTP_200_OK,
)
async def get_message_page(
    user: user_dependency,
    channel_id: UUID,
    before: str | None = Query(
        None,
        max_length=512,
        description="`next_cursor` from the previous page. Omit for the newest page",
    ),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    message_service: MessageService = Depends(get_message_service),
):
    """A page of the channel's history, oldest first, for members only."""
    return await message_service.get_message_page(
        user, str(channel_id), before=before, limit=limit
    )


@channel_messages_router.get(
    "/{channel_id}/changes",
    response_model=ChangeFeed,
    status_code=status.HTTP_200_OK,
)
async def get_changes(
    user: user_dependency,
    channel_id: UUID,
    after: int = Query(
        ...,
        ge=0,
        description="The highest change number already applied. 0 for everything",
    ),
    limit: int = Query(DEFAULT_CHANGES_SIZE, ge=1, le=MAX_CHANGES_SIZE),
    message_service: MessageService = Depends(get_message_service),
):
    """Messages created, edited or deleted after `after`, in the order they
    happened, deleted ones as tombstones. For members only."""
    return await message_service.get_changes(
        user, str(channel_id), after=after, limit=limit
    )


@router.patch(
    "/{message_id}",
    response_model=MessageResponse,
    dependencies=[Depends(limit_user(MESSAGE_WRITE_USER))],
)
async def edit_message(
    message_id: PathId,
    edit: MessageEdit,
    user: user_dependency,
    message_service: MessageService = Depends(get_message_service),
):
    """Change your own message's text. Nobody can edit anyone else's."""
    return await message_service.edit_message(user, message_id, edit)


@router.delete(
    "/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(limit_user(MESSAGE_WRITE_USER))],
)
async def delete_message(
    message_id: PathId,
    user: user_dependency,
    message_service: MessageService = Depends(get_message_service),
):
    """Delete your own message, or in a guild, that of someone you outrank."""
    await message_service.delete_message(user, message_id.lower())
