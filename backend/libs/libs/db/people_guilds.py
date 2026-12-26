"""A user's friends, friend requests, guilds and guild invites, and how each is written out.

As in `conversations.py`, two services answer this: rest_api when the client asks,
and ws_gateway in `READY`. Five requests from everyone who reconnects kept the
server's CPU full for a minute after a release (2026-12-26).
"""

from datetime import datetime, timezone
from typing import Optional

from libs.db.models import (
    FriendRequest,
    Friendship,
    Guild,
    GuildInvite,
    GuildMember,
    GuildMemberRole,
    User,
)
from libs.permissions import (
    GuildPermission,
    Standing,
    assignable_roles,
    permissions_of,
)
from pydantic import BaseModel, field_validator
from sqlalchemy import bindparam, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only


class UserResponse(BaseModel):
    """A user as anyone else is allowed to see them.

    **Every route that returns a `User` must declare a response model.** The ORM
    object carries `email` and `password_hash`, and FastAPI serialises whatever
    it is handed: without this, `GET /users/` returned both to any authenticated
    caller. Fixed 2026-08-25; do not remove a `response_model` from these routes.
    """

    id: str
    username: str
    # Null for most people, who have never uploaded one. The client falls back
    # to the letter avatar, which is the common path rather than the edge case.
    avatar_url: Optional[str] = None

    model_config = {"from_attributes": True}

    # `User.id` is a SQLAlchemy UUID column, so the attribute is a `uuid.UUID`
    # and pydantic will not narrow that to `str` on its own.
    @field_validator("id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value)


class FriendRequestResponse(BaseModel):
    id: str
    from_user_id: str
    to_user_id: str
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("id", "from_user_id", "to_user_id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value)


class GuildResponse(BaseModel):
    """A guild as one of its members sees it, with what that member may do.

    Added with the icon (Phase 19). These routes used to return the ORM row
    with no response model, which was harmless only while every column was
    public; a response model is the allowlist, and the icon added the first
    column (`icon_key`) that should not leave the server as-is.
    """

    id: str
    name: str
    description: str
    owner_id: Optional[str] = None
    icon_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    my_permissions: list[GuildPermission]
    assignable_roles: list[GuildMemberRole]

    @classmethod
    def seen_by(cls, viewer: Standing, guild: Guild) -> "GuildResponse":
        return cls(
            id=guild.id,
            name=guild.name,
            description=guild.description,
            owner_id=guild.owner_id,
            icon_url=guild.icon_url,
            created_at=guild.created_at,
            updated_at=guild.updated_at,
            my_permissions=permissions_of(viewer),
            assignable_roles=assignable_roles(viewer),
        )

    @field_validator("id", "owner_id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value) if value is not None else None


class GuildInviteSummary(BaseModel):
    """A pending invite, as the invited user needs to see it.

    Carries the guild name so the list does not need a second round trip, and
    the guild id because accepting is scoped to the guild's route. The inviter
    is optional: invites created before the column existed have none, and the
    inviter may have deleted their account since.
    """

    invite_id: str
    guild_id: str
    guild_name: str
    inviter_id: Optional[str] = None
    inviter_username: Optional[str] = None
    expires_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("invite_id", "guild_id", "inviter_id", mode="before")
    @classmethod
    def _as_str(cls, value):
        return str(value) if value is not None else None


# Built once, as in `conversations.py`. Each has an order, or a list would move
# around between one answer and the next.
_USER_ID = bindparam("user_id")

_FRIENDS = (
    select(User)
    .options(load_only(User.id, User.username, User.avatar_key))
    .join(
        Friendship,
        or_(Friendship.user_1_id == User.id, Friendship.user_2_id == User.id),
    )
    .where(
        or_(Friendship.user_1_id == _USER_ID, Friendship.user_2_id == _USER_ID),
        User.id != _USER_ID,
    )
    .order_by(Friendship.created_at, User.id)
)

_FRIEND_REQUESTS = (
    select(FriendRequest)
    .where(
        or_(FriendRequest.to_user_id == _USER_ID, FriendRequest.from_user_id == _USER_ID)
    )
    .order_by(FriendRequest.created_at, FriendRequest.id)
)

_GUILDS = (
    select(Guild, GuildMember.role)
    .join(GuildMember, GuildMember.guild_id == Guild.id)
    .where(GuildMember.user_id == _USER_ID)
    .order_by(Guild.created_at, Guild.id)
)

# Outer join on the inviter: the column is nullable, and an inner join would
# silently hide every invite that predates it.
_inviter = aliased(User)
_GUILD_INVITES = (
    select(
        GuildInvite.invite_id,
        GuildInvite.guild_id,
        Guild.name.label("guild_name"),
        GuildInvite.inviter_id,
        _inviter.username.label("inviter_username"),
        GuildInvite.expires_at,
    )
    .join(Guild, Guild.id == GuildInvite.guild_id)
    .outerjoin(_inviter, _inviter.id == GuildInvite.inviter_id)
    .where(GuildInvite.user_id == _USER_ID, GuildInvite.expires_at > bindparam("now"))
    .order_by(GuildInvite.expires_at, GuildInvite.invite_id)
)


async def get_friends(db: AsyncSession, user_id: str) -> list[User]:
    """Rows, not `UserResponse`: a route must declare that itself."""
    return (await db.scalars(_FRIENDS, {"user_id": user_id})).all()


async def get_friend_requests(
    db: AsyncSession, user_id: str
) -> tuple[list[FriendRequest], list[FriendRequest]]:
    """Those waiting for this user, and those they sent."""
    incoming, outgoing = [], []
    for request in await db.scalars(_FRIEND_REQUESTS, {"user_id": user_id}):
        mine = str(request.from_user_id) == str(user_id)
        (outgoing if mine else incoming).append(request)
    return incoming, outgoing


async def get_user_guilds(
    db: AsyncSession, user_id: str, guild_id: str | None = None
) -> list[GuildResponse]:
    """The guilds this user is in, or only `guild_id`, as they see them."""
    query = _GUILDS if guild_id is None else _GUILDS.where(Guild.id == guild_id)
    return [
        GuildResponse.seen_by(
            Standing(role, is_owner=str(guild.owner_id) == str(user_id)), guild
        )
        for guild, role in await db.execute(query, {"user_id": user_id})
    ]


async def get_guild_invites(db: AsyncSession, user_id: str) -> list[GuildInviteSummary]:
    """Invites waiting for this user.

    Without this the only way to learn about an invite is the realtime event,
    which a reload throws away.
    """
    rows = await db.execute(
        _GUILD_INVITES, {"user_id": user_id, "now": datetime.now(timezone.utc)}
    )
    return [GuildInviteSummary.model_validate(row) for row in rows]
