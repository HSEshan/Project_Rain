"""Putting ended sessions back on the revocation list.

Ending a session writes it to Postgres and then to Redis (`_end_family`). The
second write can be lost: Redis fails at that moment, rest_api stops between the
two, or Redis restarts without its latest keys. The session's access token would
then keep working until it expires, with nobody able to end it. So every minute
the list is filled in from Postgres, which is the record.

The gateway's own recheck reads the same list, so it closes any socket that was
missed within another minute.
"""

from datetime import timedelta

import structlog
from libs.db import RefreshToken, generate_timestamp
from libs.sessions import relist
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased
from src.core.config import REVOCATION_SECONDS
from src.realtime.publisher import realtime_publisher

logger = structlog.get_logger()


async def relist_ended_sessions(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """List every session that ended while its access tokens could still be
    valid. Returns how many were missing."""
    now = generate_timestamp()
    live = aliased(RefreshToken)
    async with sessionmaker() as db:
        rows = await db.execute(
            select(RefreshToken.family_id, func.max(RefreshToken.revoked_at))
            .where(
                RefreshToken.revoked_at > now - timedelta(seconds=REVOCATION_SECONDS),
                # Renewing spends a token as well. The session has ended only
                # when no live one is left.
                ~select(live.id)
                .where(
                    live.family_id == RefreshToken.family_id,
                    live.revoked_at.is_(None),
                )
                .exists(),
            )
            .group_by(RefreshToken.family_id)
        )
        ended = {
            str(family_id): REVOCATION_SECONDS - int((now - ended_at).total_seconds())
            for family_id, ended_at in rows
        }
    missing = await relist(realtime_publisher.redis, ended)
    if missing:
        logger.warning("Ended sessions were missing from the list", count=missing)
    return missing
