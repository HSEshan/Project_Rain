"""Removing tombstones once no client needs them (Phase 26 A6).

A deleted message stays as a tombstone so `/changes` can tell a client that
missed the delete. That is only worth keeping for as long as a client might
still be catching up, so after `TOMBSTONE_RETENTION` the row goes for good.

Each channel remembers the highest change number it purged (`purged_seq`).
A client whose cursor is below it could have missed one of those deletes, and
`/changes` answers it with `reload` rather than a feed with a hole in it.
"""

from datetime import datetime, timedelta

import structlog
from libs.db import Channel, Message, generate_timestamp
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = structlog.get_logger()

TOMBSTONE_RETENTION = timedelta(days=7)

# Rows per transaction, so one purge never holds many locks for long
PURGE_BATCH = 500


async def purge_tombstones_once(
    db: AsyncSession, older_than: datetime, limit: int = PURGE_BATCH
) -> int:
    """Delete up to `limit` tombstones deleted before `older_than`, in one
    transaction with the `purged_seq` that records them. Returns how many.

    Lock channels before messages, as teardown does. Skip busy channels
    so a purge never waits behind a send.
    """
    async with db.begin():
        candidates = await db.execute(
            select(Message.id)
            .join(Channel, Channel.id == Message.channel_id)
            .where(Message.deleted_at < older_than)
            .order_by(Channel.id)
            .limit(limit)
            .with_for_update(of=Channel, key_share=True, skip_locked=True)
        )
        ids = list(candidates.scalars())
        if not ids:
            return 0
        rows = (
            await db.execute(
                select(Message.id, Message.channel_id, Message.change_seq)
                .where(Message.id.in_(ids), Message.deleted_at < older_than)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not rows:
            return 0

        highest: dict[str, int] = {}
        for _, channel_id, change_seq in rows:
            key = str(channel_id)
            highest[key] = max(highest.get(key, 0), change_seq)

        await db.execute(delete(Message).where(Message.id.in_([row.id for row in rows])))
        for channel_id in sorted(highest):
            await db.execute(
                update(Channel)
                .where(Channel.id == channel_id)
                .values(purged_seq=func.greatest(Channel.purged_seq, highest[channel_id]))
            )
    return len(rows)


async def purge_tombstones(
    sessionmaker: async_sessionmaker[AsyncSession],
    retention: timedelta = TOMBSTONE_RETENTION,
) -> int:
    """Purge every tombstone older than `retention`, a batch at a time."""
    cutoff = generate_timestamp(-retention)
    total = 0
    while True:
        async with sessionmaker() as db:
            purged = await purge_tombstones_once(db, cutoff)
        total += purged
        if purged < PURGE_BATCH:
            break
    if total:
        logger.info("Purged message tombstones", count=total)
    return total
