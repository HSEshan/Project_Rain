from datetime import datetime
from typing import Optional

from libs.db.base import Base, generate_id, generate_timestamp
from sqlalchemy import UUID, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column


# Checked at the socket, the only way a message is written. Not on the column:
# Postgres would refuse a longer row, and a bad row fails its whole batch.
MAX_MESSAGE_LENGTH = 4000


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # History is read a page at a time, newest first, by
        # `(created_at, id) < cursor` within one channel. This index is that
        # order, so a page is a range scan that stops after `limit` rows however
        # long the channel is. Its leftmost column also serves every plain
        # `channel_id =` lookup, which is why there is no index on that alone.
        Index("ix_messages_channel_id_created_at_id", "channel_id", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(
        UUID, primary_key=True, index=True, default=generate_id
    )
    content: Mapped[str] = mapped_column(String, nullable=False)
    sender_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("users.id"), nullable=False, index=True
    )
    channel_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("channels.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=generate_timestamp
    )
    # Null for the overwhelming majority, and how the client knows to say so
    edited_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
