from datetime import datetime

from libs.db.base import Base, generate_id, generate_timestamp
from sqlalchemy import UUID, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column


class Friendship(Base):
    __tablename__ = "friendships"

    user_1_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    user_2_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=generate_timestamp
    )


class FriendRequest(Base):
    __tablename__ = "friend_requests"

    id: Mapped[str] = mapped_column(
        UUID, primary_key=True, default=generate_id
    )
    from_user_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    to_user_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=generate_timestamp
    )


# One request between two people, whichever of them sent it. The SQLite the
# service tests use has no `least`, so there the rule is only the service's check.
Index(
    "uq_friend_requests_pair",
    func.least(FriendRequest.from_user_id, FriendRequest.to_user_id),
    func.greatest(FriendRequest.from_user_id, FriendRequest.to_user_id),
    unique=True,
).ddl_if(dialect="postgresql")
