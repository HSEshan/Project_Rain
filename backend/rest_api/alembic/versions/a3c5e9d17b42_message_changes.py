"""message changes

Two steps of tasks.md Phase 26 in one revision.

**A2b, contract.** `messages.seq` becomes NOT NULL. Any row a gateway from
before A2 inserted while that deploy was rolling has no number; it is given
the next numbers after its channel's current ones, in `(created_at, id)`
order, and the counter moves past them. On a database where every row is
already numbered (production had none missing) the first two statements
change nothing.

**A3, expand.** Edits and deletes take a number from the same counter as
messages do, and a deleted message stays as a tombstone so that a client
catching up can be told it went:

- `change_seq` is the number of the row's latest change. On creation it equals
  `seq`; an edit or a delete moves it to a new number. "Everything after N" is
  then `change_seq > N`, tombstones included.
- `deleted_at` marks a tombstone. Its text is cleared and its images deleted
  when it is deleted, as before; only the row stays.

`change_seq` is nullable for one deploy, for the same reason `seq` was: this
migration runs on rest_api's start, while the previous ws_gateway still inserts
rows without it. Existing rows get `change_seq = seq`, which is unique per
channel because both come from one counter.

Revision ID: a3c5e9d17b42
Revises: f2b8a61c4d07
Create Date: 2026-12-08 23:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a3c5e9d17b42"
down_revision: Union[str, None] = "f2b8a61c4d07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A2b: number stragglers after the channel's current numbers
    op.execute(
        """
        UPDATE messages AS m
        SET seq = numbered.n
        FROM (
            SELECT msg.id,
                   c.last_seq + row_number() OVER (
                       PARTITION BY msg.channel_id ORDER BY msg.created_at, msg.id
                   ) AS n
            FROM messages AS msg
            JOIN channels AS c ON c.id = msg.channel_id
            WHERE msg.seq IS NULL
        ) AS numbered
        WHERE m.id = numbered.id
        """
    )
    op.execute(
        """
        UPDATE channels AS c
        SET last_seq = top.max_seq
        FROM (
            SELECT channel_id, max(seq) AS max_seq
            FROM messages
            GROUP BY channel_id
        ) AS top
        WHERE c.id = top.channel_id AND c.last_seq < top.max_seq
        """
    )
    op.alter_column("messages", "seq", existing_type=sa.BigInteger(), nullable=False)

    # A3: change numbers and tombstones
    op.add_column("messages", sa.Column("change_seq", sa.BigInteger(), nullable=True))
    op.add_column(
        "messages",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("UPDATE messages SET change_seq = seq")
    op.create_unique_constraint(
        "uq_messages_channel_id_change_seq", "messages", ["channel_id", "change_seq"]
    )


def downgrade() -> None:
    # Tombstones would become visible messages with no text
    op.execute("DELETE FROM messages WHERE deleted_at IS NOT NULL")
    op.drop_constraint(
        "uq_messages_channel_id_change_seq", "messages", type_="unique"
    )
    op.drop_column("messages", "deleted_at")
    op.drop_column("messages", "change_seq")
    op.alter_column("messages", "seq", existing_type=sa.BigInteger(), nullable=True)
