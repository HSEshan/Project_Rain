"""tombstone purge: channels.purged_seq and a partial index on deleted_at

tasks.md Phase 26 A6. Tombstones older than the retention window are deleted
for good by an hourly job (`src/message/purge.py`). Each channel records the
highest change number it purged, so `/changes` can tell a client whose cursor
is older than that to reload rather than hand it a feed missing deletes.

Nothing has been purged before this, so every channel starts at 0, which no
cursor is below. The index is partial: it holds only deleted rows, which is
all the purge reads and a small fraction of the table.

Revision ID: e9c2a4f7b1d5
Revises: d7a3e5c1b9f4
Create Date: 2026-12-14 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e9c2a4f7b1d5"
down_revision: Union[str, None] = "d7a3e5c1b9f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column("purged_seq", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.create_index(
        "ix_messages_deleted_at",
        "messages",
        ["deleted_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_messages_deleted_at",
        table_name="messages",
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )
    op.drop_column("channels", "purged_seq")
