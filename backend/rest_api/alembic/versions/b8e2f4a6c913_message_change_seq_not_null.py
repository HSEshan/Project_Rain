"""message change_seq not null

tasks.md Phase 26 A3b, the contract half of `a3c5e9d17b42`. That revision
added `messages.change_seq` as nullable because the gateway it replaced did
not write it. Every gateway now does, so any row still without one came from
that deploy window. It was never edited or deleted (either would have given it
a number), so its latest change is its creation, and `change_seq = seq` is
both correct and unique: no other change in the channel took that number.

Production had no such row when this was written; the UPDATE is a no-op there.

Revision ID: b8e2f4a6c913
Revises: a3c5e9d17b42
Create Date: 2026-12-09 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b8e2f4a6c913"
down_revision: Union[str, None] = "a3c5e9d17b42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE messages SET change_seq = seq WHERE change_seq IS NULL")
    op.alter_column(
        "messages", "change_seq", existing_type=sa.BigInteger(), nullable=False
    )


def downgrade() -> None:
    op.alter_column(
        "messages", "change_seq", existing_type=sa.BigInteger(), nullable=True
    )
