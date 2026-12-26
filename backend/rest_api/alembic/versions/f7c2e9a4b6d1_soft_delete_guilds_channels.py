"""soft delete for guilds and channels

Two nullable columns, so no row is rewritten.

The downgrade removes everything deleted but not purged yet, for good. On a
server with real data, back up and ask the owner first.

Revision ID: f7c2e9a4b6d1
Revises: d8b3f6a1c5e9
Create Date: 2026-12-26 04:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'f7c2e9a4b6d1'
down_revision: Union[str, None] = 'd8b3f6a1c5e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in ('guilds', 'channels'):
        op.add_column(table, sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    # Without the column nothing says these are deleted, and code from before it
    # would find them again (the demo looks its guild up by name)
    op.execute("DELETE FROM messages WHERE channel_id IN (SELECT id FROM channels WHERE deleted_at IS NOT NULL)")
    op.execute("DELETE FROM channels WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM guilds WHERE deleted_at IS NOT NULL")
    for table in ('channels', 'guilds'):
        op.drop_column(table, 'deleted_at')
