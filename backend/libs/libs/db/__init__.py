"""Shared SQLAlchemy layer.

`rest_api` and `ws_gateway` both talk to the same Postgres database. Before
this package they each carried their own copy of `Channel`, `User` and
`Message`, which drifted (one used `datetime.now(timezone.utc)` evaluated at
import time as a column default). There is now one definition.

Importing `libs.db` requires the `db` extra (`pip install libs[db]`);
`event_consumer` and `lease_manager` must not use it — they have no Postgres
dependency by design.
"""

from libs.db.base import (
    Base,
    generate_id,
    generate_timestamp,
    generate_timestamp_iso,
)
from libs.db.models import (
    MAX_ATTACHMENTS_PER_MESSAGE,
    MAX_MESSAGE_LENGTH,
    Attachment,
    BIO_MAX_LENGTH,
    CALLABLE_CHANNEL_TYPES,
    DIRECT_CHANNEL_TYPES,
    MAX_GROUP_DM_MEMBERS,
    Channel,
    ChannelMember,
    ChannelType,
    FriendRequest,
    Friendship,
    Guild,
    GuildBan,
    GuildInvite,
    GuildInviteLink,
    GuildMember,
    GuildMemberRole,
    GuildMemberStatus,
    Message,
    OutboxEvent,
    RefreshToken,
    User,
)
from libs.db.sequence import allocate_seqs
from libs.db.session import create_engine, create_session_factory

__all__ = [
    "MAX_ATTACHMENTS_PER_MESSAGE",
    "Attachment",
    "BIO_MAX_LENGTH",
    "CALLABLE_CHANNEL_TYPES",
    "DIRECT_CHANNEL_TYPES",
    "MAX_GROUP_DM_MEMBERS",
    "Base",
    "allocate_seqs",
    "Channel",
    "ChannelMember",
    "ChannelType",
    "FriendRequest",
    "Friendship",
    "Guild",
    "GuildBan",
    "GuildInvite",
    "GuildInviteLink",
    "GuildMember",
    "GuildMemberRole",
    "GuildMemberStatus",
    "Message",
    "OutboxEvent",
    "RefreshToken",
    "User",
    "create_engine",
    "create_session_factory",
    "generate_id",
    "generate_timestamp",
    "generate_timestamp_iso",
]
