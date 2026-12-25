"""Every ORM model, imported for its side effect of registering on `Base`.

Alembic autogenerate and any `create_all` only see tables that have been
imported, so nothing here may be dropped even if it looks unused.
"""

from libs.db.models.attachment import MAX_ATTACHMENTS_PER_MESSAGE, Attachment
from libs.db.models.channel import (
    CALLABLE_CHANNEL_TYPES,
    DIRECT_CHANNEL_TYPES,
    MAX_GROUP_DM_MEMBERS,
    Channel,
    ChannelMember,
    ChannelType,
)
from libs.db.models.friendship import FriendRequest, Friendship
from libs.db.models.guild import (
    Guild,
    GuildAuditEntry,
    GuildBan,
    GuildInvite,
    GuildInviteLink,
    GuildMember,
    GuildMemberRole,
    GuildMemberStatus,
)
from libs.db.models.message import MAX_MESSAGE_LENGTH, Message
from libs.db.models.outbox import OutboxEvent
from libs.db.models.session import RefreshToken
from libs.db.models.user import BIO_MAX_LENGTH, User

__all__ = [
    "MAX_ATTACHMENTS_PER_MESSAGE",
    "MAX_MESSAGE_LENGTH",
    "Attachment",
    "BIO_MAX_LENGTH",
    "CALLABLE_CHANNEL_TYPES",
    "DIRECT_CHANNEL_TYPES",
    "MAX_GROUP_DM_MEMBERS",
    "Channel",
    "ChannelMember",
    "ChannelType",
    "FriendRequest",
    "Friendship",
    "Guild",
    "GuildAuditEntry",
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
]
