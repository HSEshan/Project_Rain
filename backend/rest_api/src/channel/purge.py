"""Removing deleted channels and guilds for good.

Deleting one hides it at once and keeps its content for `DELETED_RETENTION`, so
that a mistake can still be put right by hand. After that this removes it, a
batch of messages at a time: a busy channel is too much for one transaction.

Off unless `PURGE_DELETED` is set.
"""

from datetime import datetime, timedelta

import structlog
from libs.db import Channel, Guild, Message, generate_timestamp
from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from src.core.config import settings
from src.media.storage import delete_quietly

logger = structlog.get_logger()

DELETED_RETENTION = timedelta(days=7)

# Messages per transaction
PURGE_BATCH = 500


async def purge_channel_once(db: AsyncSession, older_than: datetime) -> bool | None:
    """One batch of messages from one deleted channel, or the channel itself
    once it is empty. True if it took the channel, None if nothing is left.

    Attachments lose their message with it, and the media sweep collects them.
    """
    async with db.begin():
        channel_id = await db.scalar(
            select(Channel.id)
            .where(Channel.deleted_at < older_than)
            .order_by(Channel.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if channel_id is None:
            return None
        batch = (
            select(Message.id).where(Message.channel_id == channel_id).limit(PURGE_BATCH)
        )
        removed = await db.execute(delete(Message).where(Message.id.in_(batch)))
        if removed.rowcount == PURGE_BATCH:
            return False
        await db.execute(delete(Channel).where(Channel.id == channel_id))
        return True


async def purge_guilds(db: AsyncSession, older_than: datetime) -> int:
    """Deleted guilds whose channels are gone. Bans and the audit log go by
    cascade, the icon once that is committed."""
    async with db.begin():
        rows = (
            await db.execute(
                select(Guild.id, Guild.icon_key)
                .where(
                    Guild.deleted_at < older_than,
                    ~exists().where(Channel.guild_id == Guild.id),
                )
                .with_for_update(skip_locked=True)
            )
        ).all()
        await db.execute(delete(Guild).where(Guild.id.in_([row.id for row in rows])))
    await delete_quietly([row.icon_key for row in rows])
    return len(rows)


async def purge_deleted(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Everything deleted longer ago than `DELETED_RETENTION`."""
    if not settings.PURGE_DELETED:
        return 0
    cutoff = generate_timestamp(-DELETED_RETENTION)
    channels = 0
    while True:
        async with sessionmaker() as db:
            took_channel = await purge_channel_once(db, cutoff)
        if took_channel is None:
            break
        channels += took_channel
    async with sessionmaker() as db:
        guilds = await purge_guilds(db, cutoff)
    if channels or guilds:
        logger.info("Purged deleted channels and guilds", channels=channels, guilds=guilds)
    return channels + guilds
