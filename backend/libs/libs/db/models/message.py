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
)
from sqlalchemy.orm import Mapped, mapped_column


# Checked at the socket, the only way a message is written. Not on the column:
# Postgres would refuse a longer row, and a bad row fails its whole batch.
MAX_MESSAGE_LENGTH = 4000


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # Unread counts and last activity read `created_at` within a channel
        # (until Phase 26 A5 moves read positions to seq). Its leftmost column
        # also serves every plain `channel_id =` lookup, which is why there is
        # no index on that alone.
        Index("ix_messages_channel_id_created_at_id", "channel_id", "created_at", "id"),
        # Two messages with one number would make "after seq N" ambiguous. The
        # allocator makes that impossible; these make a bug in it loud. They
        # are also the indexes history pages and the change feed read.
        UniqueConstraint("channel_id", "seq"),
        UniqueConstraint("channel_id", "change_seq"),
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
    # Nullable only until the contract migration (Phase 26 A3b): a gateway
    # from before this column could still insert while a deploy is rolling.
    change_seq: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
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
