"""The guild audit log: who did what to a guild, and when.

`record` runs in the transaction of the change it describes. Both are kept or
neither is, so an entry needs no queue and no retry, and can be neither missing
nor made up. That transaction must already hold the guild, or a channel in it:
the entry refers to the guild's row, and taking that last can deadlock with the
guild being deleted.

Only what one member does to the guild or to another member is recorded. Leaving,
or deleting your own message, is nobody else's business.
"""

from datetime import timedelta
from enum import StrEnum

import structlog
from fastapi import Depends
from libs.db import GuildAuditEntry, User, generate_timestamp
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased
from src.auth.utils import CurrentUser
from src.database.core import get_db
from src.database.service import BaseService
from src.guild.permissions import GuildPermission
from src.guild.repository import GuildRepository
from src.guild.schemas import AuditEntryResponse

logger = structlog.get_logger()

# The guild settings screen states this number
AUDIT_RETENTION = timedelta(days=90)
AUDIT_PAGE = 50


class AuditAction(StrEnum):
    """Stored as text, so a new action needs no migration."""

    MEMBER_KICKED = "member_kicked"
    MEMBER_BANNED = "member_banned"
    BAN_LIFTED = "ban_lifted"
    ROLE_CHANGED = "role_changed"  # from, to
    OWNERSHIP_TRANSFERRED = "ownership_transferred"
    GUILD_RENAMED = "guild_renamed"  # from, to
    DESCRIPTION_CHANGED = "description_changed"
    ICON_CHANGED = "icon_changed"
    ICON_REMOVED = "icon_removed"
    CHANNEL_CREATED = "channel_created"  # channel
    CHANNEL_DELETED = "channel_deleted"  # channel
    INVITE_LINK_REVOKED = "invite_link_revoked"  # never the code
    MESSAGE_DELETED = "message_deleted"  # channel; never the text


def record(
    db: AsyncSession,
    guild_id: str,
    actor: CurrentUser,
    action: AuditAction,
    target_id: str | None = None,
    details: dict[str, str] | None = None,
) -> None:
    """Add an entry to the caller's transaction."""
    if not db.in_transaction():
        raise RuntimeError("An audit entry belongs to the transaction of its change")
    db.add(
        GuildAuditEntry(
            guild_id=guild_id,
            actor_id=actor.id,
            action=action.value,
            target_id=target_id,
            details=details or {},
        )
    )


class AuditLogService(BaseService):
    async def list_entries(
        self, user: CurrentUser, guild_id: str, before: int | None = None
    ) -> list[AuditEntryResponse]:
        """Newest first, one page at a time. `before` is the last id of the previous page."""
        actor, target = aliased(User), aliased(User)
        async with self.db.begin():
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.VIEW_AUDIT_LOG
            )
            query = (
                select(GuildAuditEntry, actor.username, target.username)
                .outerjoin(actor, actor.id == GuildAuditEntry.actor_id)
                .outerjoin(target, target.id == GuildAuditEntry.target_id)
                .where(GuildAuditEntry.guild_id == guild_id)
                .order_by(GuildAuditEntry.id.desc())
                .limit(AUDIT_PAGE)
            )
            if before is not None:
                query = query.where(GuildAuditEntry.id < before)
            rows = (await self.db.execute(query)).all()
        return [
            AuditEntryResponse(
                id=entry.id,
                action=entry.action,
                actor_username=actor_name,
                target_username=target_name,
                details=entry.details,
                created_at=entry.created_at,
            )
            for entry, actor_name, target_name in rows
        ]


async def purge_audit_log(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Delete entries older than `AUDIT_RETENTION`."""
    async with sessionmaker() as db, db.begin():
        result = await db.execute(
            delete(GuildAuditEntry).where(
                GuildAuditEntry.created_at < generate_timestamp(-AUDIT_RETENTION)
            )
        )
    if result.rowcount:
        logger.info("Purged guild audit entries", count=result.rowcount)
    return result.rowcount


def get_audit_log_service(db: AsyncSession = Depends(get_db)) -> AuditLogService:
    return AuditLogService(db)
