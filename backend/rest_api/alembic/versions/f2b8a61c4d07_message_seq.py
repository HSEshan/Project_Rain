"""message seq

Per-channel sequence numbers (tasks.md Phase 26 A2): `channels.last_seq` is
the counter, `messages.seq` the number each message was given.

This is the **expand** half. `messages.seq` stays nullable here because the
rest_api container runs this migration on start, while the previous ws_gateway
is still running and inserting messages without a number. Making it NOT NULL
now would make those inserts fail for the seconds until ws_gateway is
replaced. The contract revision (Phase 26 A2b) numbers any row that slipped
through in that window and then sets NOT NULL, one deploy later.

Existing messages are numbered 1..n per channel in `(created_at, id)` order,
the same order history has always been shown in, and each channel's counter
is set to its highest number.

Revision ID: f2b8a61c4d07
Revises: e41a7c2d9b63
Create Date: 2026-12-08 21:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f2b8a61c4d07"
down_revision: Union[str, None] = "e41a7c2d9b63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column("last_seq", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column("messages", sa.Column("seq", sa.BigInteger(), nullable=True))

    op.execute(
        """
        UPDATE messages AS m
        SET seq = numbered.n
        FROM (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY channel_id ORDER BY created_at, id
                   ) AS n
            FROM messages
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
        WHERE c.id = top.channel_id
        """
    )

    op.create_unique_constraint(
        "uq_messages_channel_id_seq", "messages", ["channel_id", "seq"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_messages_channel_id_seq", "messages", type_="unique")
    op.drop_column("messages", "seq")
    op.drop_column("channels", "last_seq")
