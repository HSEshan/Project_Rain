"""channel member last_read_seq

tasks.md Phase 26 A5. The read position becomes a message number instead of
a time: everything numbered at or below `last_read_seq` has been seen. A
number cannot be ahead of the server's clock or tie with another message, and
it is the same number every live event and history page already carries.

Each membership is numbered from the time it replaces: the newest message
created at or before `last_read_at` (or `joined_at`, which stood in for a
null), and 0 where there is none. `last_read_at` stays for one deploy, because
tabs still running the old client read it.

Revision ID: c4d1a7e9f2b6
Revises: b8e2f4a6c913
Create Date: 2026-12-09 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c4d1a7e9f2b6"
down_revision: Union[str, None] = "b8e2f4a6c913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channel_members", sa.Column("last_read_seq", sa.BigInteger(), nullable=True)
    )
    op.execute(
        """
        UPDATE channel_members AS cm
        SET last_read_seq = coalesce(
            (
                SELECT max(m.seq) FROM messages AS m
                WHERE m.channel_id = cm.channel_id
                  AND m.created_at <= coalesce(cm.last_read_at, cm.joined_at)
            ),
            0
        )
        """
    )
    op.alter_column(
        "channel_members", "last_read_seq", existing_type=sa.BigInteger(), nullable=False
    )


def downgrade() -> None:
    op.drop_column("channel_members", "last_read_seq")
