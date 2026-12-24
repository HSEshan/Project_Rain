"""one of each: memberships, friend requests, emails and usernames

The services already check all of this. These hold when two requests pass the
check at the same moment. No row is changed: a database that already breaks one
of the rules stops here and keeps its old schema.

Memberships, friendships and friend requests now go with the channel or account
they belong to. Messages do not, so no stray delete can take a history with it.

Revision ID: b5e1d7c3a9f2
Revises: a8d4f1c6e2b7
Create Date: 2026-12-24

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b5e1d7c3a9f2"
down_revision: Union[str, None] = "a8d4f1c6e2b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CASCADES = [
    ("channel_members", "channel_id", "channels"),
    ("channel_members", "user_id", "users"),
    ("friendships", "user_1_id", "users"),
    ("friendships", "user_2_id", "users"),
    ("friend_requests", "from_user_id", "users"),
    ("friend_requests", "to_user_id", "users"),
]


def _replace_foreign_keys(ondelete: str | None) -> None:
    # By column, not by name: databases older than the naming convention have
    # the names Postgres gave them.
    inspector = sa.inspect(op.get_bind())
    for table, column, parent in CASCADES:
        [name] = [
            key["name"]
            for key in inspector.get_foreign_keys(table)
            if key["constrained_columns"] == [column]
        ]
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(
            op.f(f"fk_{table}_{column}_{parent}"),
            table,
            parent,
            [column],
            ["id"],
            ondelete=ondelete,
        )


def upgrade() -> None:
    op.create_unique_constraint(
        op.f("uq_channel_members_channel_id_user_id"),
        "channel_members",
        ["channel_id", "user_id"],
    )
    op.create_index(
        op.f("ix_channel_members_user_id_channel_id"),
        "channel_members",
        ["user_id", "channel_id"],
    )
    # The two above start with these columns
    op.drop_index("ix_channel_members_channel_id", table_name="channel_members")
    op.drop_index("ix_channel_members_user_id", table_name="channel_members")

    op.create_index(
        "uq_friend_requests_pair",
        "friend_requests",
        [
            sa.text("LEAST(from_user_id, to_user_id)"),
            sa.text("GREATEST(from_user_id, to_user_id)"),
        ],
        unique=True,
    )
    op.create_check_constraint(
        op.f("ck_users_email_lowercase"), "users", "email = lower(email)"
    )
    op.create_index(
        "uq_users_username_lower", "users", [sa.text("lower(username)")], unique=True
    )
    _replace_foreign_keys("CASCADE")


def downgrade() -> None:
    _replace_foreign_keys(None)
    op.drop_index("uq_users_username_lower", table_name="users")
    op.drop_constraint(op.f("ck_users_email_lowercase"), "users", type_="check")
    op.drop_index("uq_friend_requests_pair", table_name="friend_requests")
    op.create_index("ix_channel_members_user_id", "channel_members", ["user_id"])
    op.create_index("ix_channel_members_channel_id", "channel_members", ["channel_id"])
    op.drop_index(
        op.f("ix_channel_members_user_id_channel_id"), table_name="channel_members"
    )
    op.drop_constraint(
        op.f("uq_channel_members_channel_id_user_id"), "channel_members", type_="unique"
    )
