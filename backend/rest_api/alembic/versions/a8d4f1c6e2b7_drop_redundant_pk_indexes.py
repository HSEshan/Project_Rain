"""drop redundant primary key indexes

Drop the separate indexes on single-column primary keys and on the first
column of composite primary keys. PostgreSQL already indexes those columns
as part of the primary key. Keep the indexes on later columns because
lookups by those columns alone cannot use the leading key column.

Revision ID: a8d4f1c6e2b7
Revises: e9c2a4f7b1d5
Create Date: 2026-12-14

"""

from typing import Sequence, Union

from alembic import op


revision: str = "a8d4f1c6e2b7"
down_revision: Union[str, None] = "e9c2a4f7b1d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_users_id", table_name="users")
    op.drop_index("ix_friend_requests_id", table_name="friend_requests")
    op.drop_index("ix_friendships_user_1_id", table_name="friendships")
    op.drop_index("ix_guilds_id", table_name="guilds")
    op.drop_index("ix_channels_id", table_name="channels")
    op.drop_index("ix_guild_invites_guild_id", table_name="guild_invites")
    op.drop_index("ix_guild_members_guild_id", table_name="guild_members")
    op.drop_index("ix_channel_members_id", table_name="channel_members")
    op.drop_index("ix_messages_id", table_name="messages")
    op.drop_index("ix_attachments_id", table_name="attachments")
    op.drop_index("ix_refresh_tokens_id", table_name="refresh_tokens")


def downgrade() -> None:
    op.create_index("ix_refresh_tokens_id", "refresh_tokens", ["id"], unique=False)
    op.create_index("ix_attachments_id", "attachments", ["id"], unique=False)
    op.create_index("ix_messages_id", "messages", ["id"], unique=False)
    op.create_index("ix_channel_members_id", "channel_members", ["id"], unique=False)
    op.create_index(
        "ix_guild_members_guild_id", "guild_members", ["guild_id"], unique=False
    )
    op.create_index(
        "ix_guild_invites_guild_id", "guild_invites", ["guild_id"], unique=False
    )
    op.create_index("ix_channels_id", "channels", ["id"], unique=False)
    op.create_index("ix_guilds_id", "guilds", ["id"], unique=False)
    op.create_index(
        "ix_friendships_user_1_id", "friendships", ["user_1_id"], unique=False
    )
    op.create_index("ix_friend_requests_id", "friend_requests", ["id"], unique=False)
    op.create_index("ix_users_id", "users", ["id"], unique=False)
