from datetime import datetime
from typing import Optional

from libs.db.base import Base, generate_id, generate_timestamp
from sqlalchemy import (
    UUID,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column


# Checked at the socket, the only way a message is written. Not on the column:
# Postgres would refuse a longer row, and a bad row fails its whole batch.
MAX_MESSAGE_LENGTH = 4000


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # Two messages with one number would make "after seq N" ambiguous. The
        # allocator makes that impossible; these make a bug in it loud. They
        # are also the indexes history pages, the change feed, unread counts
        # and every plain `channel_id =` lookup read (channel_id leads both).
        UniqueConstraint("channel_id", "seq"),
        UniqueConstraint("channel_id", "change_seq"),
        # What the tombstone purge looks for. Partial, so it holds only the
        # few deleted rows rather than one entry per message.
        Index(
            "ix_messages_deleted_at",
            "deleted_at",
            postgresql_where=text("deleted_at IS NOT NULL"),
        ),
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
    # Position in the channel, in the order the rows were committed. Assigned
    # by `libs.db.sequence.allocate_seqs` in the same transaction as the
    # insert. Edits and deletes draw from the same counter, so the numbers of
    # messages alone skip the ones those took.
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The number of this row's latest change: `seq` when created, a new number
    # on every edit and on delete. "What changed after N" is `change_seq > N`.
    change_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # A deleted message is a tombstone: text cleared, images gone, the row
    # kept so a client catching up from an older number learns it was deleted.
    # Every read of visible messages filters on this.
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Null for the overwhelming majority, and how the client knows to say so
    edited_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
