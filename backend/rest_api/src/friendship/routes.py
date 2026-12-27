from fastapi import APIRouter, Depends, status
from libs.db.people_guilds import FriendRequestResponse, UserResponse
from src.auth.utils import user_dependency
from src.core.rate_limit import FRIEND_REQUEST_USER, limit_user
from src.friendship.schemas import FriendRequestAccept
from src.friendship.service import FriendshipService, get_friendship_service
from src.utils.ids import PathId

router = APIRouter(prefix="/friendship", tags=["friendship"])


# `response_model` is the allowlist. The service returns ORM `User` rows, and
# without it this route sent every friend's email and bcrypt hash to the client:
# the same leak `GET /users/` had, found again 2026-09-29 while adding avatars.
@router.get(
    "/friends/me",
    response_model=list[UserResponse],
    status_code=status.HTTP_200_OK,
)
async def get_user_friends(
    user: user_dependency,
    friendship_service: FriendshipService = Depends(get_friendship_service),
):
    return await friendship_service.get_user_friends(user.id)


@router.get(
    "/friends/request/me",
    response_model=list[FriendRequestResponse],
    status_code=status.HTTP_200_OK,
)
async def get_user_friend_requests(
    user: user_dependency,
    friendship_service: FriendshipService = Depends(get_friendship_service),
):
    return await friendship_service.get_friend_requests_by_user_id(user.id)


@router.get(
    "/friends/request/outgoing",
    response_model=list[FriendRequestResponse],
    status_code=status.HTTP_200_OK,
)
async def get_outgoing_friend_requests(
    user: user_dependency,
    friendship_service: FriendshipService = Depends(get_friendship_service),
):
    return await friendship_service.get_outgoing_friend_requests(user.id)


@router.post(
    "/friends/request",
    response_model=FriendRequestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(limit_user(FRIEND_REQUEST_USER))],
)
async def create_friend_request(
    current_user: user_dependency,
    to_username: str,
    friendship_service: FriendshipService = Depends(get_friendship_service),
):
    return await friendship_service.create_friend_request(current_user, to_username)


@router.post(
    "/friends/request/{friend_request_id}/accept", status_code=status.HTTP_200_OK
)
async def accept_friend_request(
    friend_request_id: PathId,
    current_user: user_dependency,
    friendship_service: FriendshipService = Depends(get_friendship_service),
) -> FriendRequestAccept:
    return await friendship_service.accept_friend_request(
        current_user, friend_request_id
    )


@router.post(
    "/friends/request/{friend_request_id}/reject", status_code=status.HTTP_200_OK
)
async def reject_friend_request(
    friend_request_id: PathId,
    current_user: user_dependency,
    friendship_service: FriendshipService = Depends(get_friendship_service),
) -> bool:
    return await friendship_service.reject_friend_request(
        current_user.id, friend_request_id
    )
