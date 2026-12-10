"""drop the time-based read position

The contract half of `c4d1a7e9f2b6`. Read positions are `last_read_seq`, and
the client that sent `up_to` and read `last_read_at` has been replaced for a
deploy, so the column goes. So does `ix_messages_channel_id_created_at_id`:
the only query left that read `created_at` within a channel was the one
translating `up_to` into a number. Plain `channel_id =` lookups, which it also
served, are served by the `(channel_id, seq)` and `(channel_id, change_seq)`
unique constraints, where `channel_id` leads too.

The downgrade brings both back, the column empty: the code before this reads
it through `coalesce(last_read_at, joined_at)` and only for the deprecated
fields, so null is a valid value there.

Revision ID: d7a3e5c1b9f4
Revises: c4d1a7e9f2b6
Create Date: 2026-12-10 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "d7a3e5c1b9f4"
down_revision: Union[str, None] = "c4d1a7e9f2b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index(
        "ix_messages_channel_id_created_at_id", table_name="messages", if_exists=True
    )
    op.drop_column("channel_members", "last_read_at")


def downgrade() -> None:
    op.add_column(
        "channel_members",
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_messages_channel_id_created_at_id",
        "messages",
        ["channel_id", "created_at", "id"],
        unique=False,
    )
