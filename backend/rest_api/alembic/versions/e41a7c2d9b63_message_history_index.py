"""message history index

History is now read a page at a time (`GET /channels/{id}/messages`), newest
first, by `(created_at, id) < cursor` within one channel. A composite index in
exactly that order makes every page a short range scan, however long the
channel. Its leftmost column serves plain `channel_id =` lookups too, so the
single-column `ix_messages_channel_id` it replaces would only cost writes.

A plain `CREATE INDEX`, not `CONCURRENTLY`: the app runs migrations inside one
transaction at startup (`src/database/migrate.py`), and a concurrent build
cannot run in a transaction. It blocks writes to `messages` while it builds,
which on this table is a moment. On a table of hundreds of millions of rows
the build would be run by hand with `CONCURRENTLY` before the deploy, and this
revision would find it already there.

Revision ID: e41a7c2d9b63
Revises: 9c134bdd88b4
Create Date: 2026-12-08 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


revision: str = "e41a7c2d9b63"
down_revision: Union[str, None] = "9c134bdd88b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_messages_channel_id_created_at_id",
        "messages",
        ["channel_id", "created_at", "id"],
        unique=False,
        if_not_exists=True,
    )
    op.drop_index("ix_messages_channel_id", table_name="messages", if_exists=True)


def downgrade() -> None:
    op.create_index(
        "ix_messages_channel_id", "messages", ["channel_id"], unique=False
    )
    op.drop_index("ix_messages_channel_id_created_at_id", table_name="messages")
