from datetime import datetime
from typing import Optional

from libs.db.base import Base, generate_id, generate_timestamp
from libs.media import media_url
from sqlalchemy import UUID, CheckConstraint, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

# How long a bio may be, in one place: the column length and the validator that
# rejects a longer one read the same number, so they cannot drift into a
# database error where there should have been a 422.
#
# 190 is Discord's limit for the same field. There is no principled number here
# and any cap is arbitrary, so the one worth picking is the one people already
# have a feel for, and it is comfortably a couple of sentences.
BIO_MAX_LENGTH = 190


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Stored lowercase, so the unique index below ignores case
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    id: Mapped[str] = mapped_column(
        UUID, primary_key=True, default=generate_id
    )
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String)
    # The first thing a user may say about themselves. Nullable rather than
    # defaulted to "": null means "never wrote one", which is what the card
    # renders a prompt for, and it is also what clearing a bio returns to.
    bio: Mapped[Optional[str]] = mapped_column(
        String(BIO_MAX_LENGTH), nullable=True
    )
    # Storage key of the avatar, never a URL: the URL depends on where media is
    # served from (see libs.media), and a key survives a change of backend.
    avatar_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=generate_timestamp
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=generate_timestamp,
        onupdate=generate_timestamp,
    )

    @property
    def avatar_url(self) -> Optional[str]:
        """What response models read. The key stays server-side."""
        return media_url(self.avatar_key)


# Names keep the case they were typed in, and are unique whatever it is
Index("uq_users_username_lower", func.lower(User.username), unique=True)
