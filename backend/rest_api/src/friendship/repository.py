from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from libs.db import FriendRequest, Friendship
from src.friendship.schemas import FriendRequestCreate
from libs.db import User
from src.user.repository import UserRepository
from src.utils.exceptions import AlreadyExistsException, NotFoundException


class FriendshipRepository:
    @staticmethod
    async def create_friend_request(
        db: AsyncSession, friend_request: FriendRequestCreate
    ) -> FriendRequest:
        to_user = await UserRepository.get_user_by_username(
            db, friend_request.to_username
        )
        if str(to_user.id) == str(friend_request.from_user_id):
            raise AlreadyExistsException("You cannot add yourself as a friend")

        # A request in either direction means one is already pending
        existing_request = await db.execute(
            select(FriendRequest).where(
                or_(
                    and_(
                        FriendRequest.from_user_id == friend_request.from_user_id,
                        FriendRequest.to_user_id == to_user.id,
                    ),
                    and_(
                        FriendRequest.from_user_id == to_user.id,
                        FriendRequest.to_user_id == friend_request.from_user_id,
                    ),
                )
            )
        )
        if existing_request.scalar_one_or_none():
            raise AlreadyExistsException("A friend request is already pending")

        # Acceptance replaces a request with a friendship in one commit.
        # Check in that order so a commit between reads cannot hide both.
        check_friendship = await FriendshipRepository.get_friendship_by_user_ids(
            db, friend_request.from_user_id, to_user.id
        )
        if check_friendship:
            raise AlreadyExistsException("Friendship already exists")

        new_friend_request = FriendRequest(
            from_user_id=friend_request.from_user_id,
            to_user_id=to_user.id,
        )
        db.add(new_friend_request)
        try:
            await db.flush()
        except IntegrityError:
            # They asked each other at the same moment, or a double click
            raise AlreadyExistsException("A friend request is already pending") from None
        await db.refresh(new_friend_request)
        return new_friend_request

    @staticmethod
    async def get_friend_requests_by_user_id(
        db: AsyncSession, user_id: str
    ) -> list[FriendRequest]:
        request = await db.execute(
            select(FriendRequest).where(FriendRequest.to_user_id == user_id)
        )
        return request.scalars().all()

    @staticmethod
    async def get_outgoing_friend_requests(
        db: AsyncSession, user_id: str
    ) -> list[FriendRequest]:
        request = await db.execute(
            select(FriendRequest).where(FriendRequest.from_user_id == user_id)
        )
        return request.scalars().all()

    @staticmethod
    async def get_friend_request_by_id(
        db: AsyncSession, friend_request_id: str, *, for_update: bool = False
    ) -> FriendRequest:
        query = select(FriendRequest).where(FriendRequest.id == friend_request_id)
        if for_update:
            # Accepting and declining race: whoever is second waits here, then
            # finds the row gone instead of acting on an answered request.
            query = query.with_for_update().execution_options(populate_existing=True)
        request = await db.execute(query)
        result = request.scalar_one_or_none()
        if not result:
            raise NotFoundException("Friend request not found")
        return result

    @staticmethod
    async def accept_friend_request(
        db: AsyncSession, user_id: str, friend_request_id: str
    ) -> Friendship:
        friend_request = await FriendshipRepository.get_friend_request_by_id(
            db, friend_request_id, for_update=True
        )
        if str(friend_request.to_user_id) != user_id:
            raise NotFoundException("Friend request not found")

        user_1_id, user_2_id = FriendshipRepository._normalize_user_ids(
            [friend_request.from_user_id, friend_request.to_user_id]
        )
        friendship = Friendship(
            user_1_id=user_1_id,
            user_2_id=user_2_id,
        )
        db.add(friendship)
        await db.flush()
        await db.refresh(friendship)
        await db.delete(friend_request)
        return friendship

    @staticmethod
    async def reject_friend_request(
        db: AsyncSession, user_id: str, friend_request_id: str
    ) -> str:
        """Delete a request addressed to `user_id`. Returns who sent it."""
        friend_request = await FriendshipRepository.get_friend_request_by_id(
            db, friend_request_id, for_update=True
        )
        if str(friend_request.to_user_id) != user_id:
            raise NotFoundException("Friend request not found")

        sender_id = str(friend_request.from_user_id)
        await db.delete(friend_request)
        await db.flush()
        return sender_id

    @staticmethod
    async def get_user_friends(db: AsyncSession, user_id: str) -> list[User]:
        result = await db.execute(
            select(User)
            .options(load_only(User.id, User.username, User.avatar_key))
            .join(
                Friendship,
                or_(Friendship.user_1_id == User.id, Friendship.user_2_id == User.id),
            )
            .where(
                or_(
                    Friendship.user_1_id == user_id,
                    Friendship.user_2_id == user_id,
                ),
                User.id != user_id,  # exclude self
            )
        )
        friends = result.scalars().all()
        return friends

    @staticmethod
    async def all_friends(db: AsyncSession, actor_id: str, member_ids: list[str]) -> bool:
        # GroupDMCreate validates distinct ids. Each sorted pair is a primary key.
        pairs = [
            FriendshipRepository._normalize_user_ids([actor_id, member_id])
            for member_id in member_ids
        ]
        pair = tuple_(Friendship.user_1_id, Friendship.user_2_id)
        count = await db.scalar(
            select(func.count()).select_from(Friendship).where(pair.in_(pairs))
        )
        return count == len(pairs)

    @staticmethod
    async def get_friendship_by_user_ids(
        db: AsyncSession, user_1_id: str, user_2_id: str
    ) -> Friendship:
        user_1_id, user_2_id = FriendshipRepository._normalize_user_ids(
            [user_1_id, user_2_id]
        )
        query = await db.execute(
            select(Friendship).where(
                Friendship.user_1_id == user_1_id,
                Friendship.user_2_id == user_2_id,
            )
        )
        result = query.scalar_one_or_none()
        return result

    @staticmethod
    def _normalize_user_ids(user_ids: list[str]) -> tuple[str, str]:
        user_id_strs = [str(user_ids[0]), str(user_ids[1])]
        if user_id_strs[0] < user_id_strs[1]:
            return user_id_strs[0], user_id_strs[1]
        else:
            return user_id_strs[1], user_id_strs[0]
