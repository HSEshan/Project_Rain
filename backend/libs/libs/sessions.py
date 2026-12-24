"""Which sessions have ended while their access tokens still look valid.

An access token is checked by its signature alone, so on its own it keeps working
after a sign-out until it expires. rest_api writes a session's id here when it
ends the session, and both services look before they trust a token. An entry lives
as long as the longest token it can matter to, so the list stays small.

Postgres (`refresh_tokens.revoked_at`) is the record; this is the fast copy.

**A Redis failure allows the request**, as in `libs.rate_limit`: otherwise an
outage of this list would sign everyone out. An entry lost that way is put back
by rest_api's `relist_ended_sessions` within a minute or two of Redis returning.
"""

import asyncio

import structlog
from libs.rediskeys import RediKeys
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger()

# Every request waits for this check, so a Redis that hangs must not be waited
# for as long as a command that matters on its own.
CHECK_TIMEOUT_SECONDS = 0.5

# Longer, because a lost write leaves the token usable, but still short: the
# answer to a sign-out deletes cookies, and arriving late it would delete those
# of whoever signed in next.
MARK_TIMEOUT_SECONDS = 1

# How many sessions `revoked_among` asks about per read
CHECK_CHUNK = 500


async def mark_revoked(redis: Redis | None, session_id: str, ttl_seconds: int) -> None:
    """Refuse this session's access tokens from now on. Never raises: the session
    is already over in Postgres, and a sign-out must not fail."""
    if redis is None:
        logger.warning("No Redis, session not on the revocation list")
        return
    try:
        async with asyncio.timeout(MARK_TIMEOUT_SECONDS):
            await redis.set(RediKeys.revoked_session(session_id), 1, ex=ttl_seconds)
    except (RedisError, OSError, TimeoutError):
        logger.exception("Session not on the revocation list", session=session_id)


async def relist(redis: Redis | None, sessions: dict[str, int]) -> int:
    """Add the ended sessions that are missing from the list, each for its number
    of seconds. Entries already there are left alone. Returns how many were added;
    raises if Redis fails, because the caller runs again soon."""
    if redis is None or not sessions:
        return 0
    pipeline = redis.pipeline(transaction=False)
    for session_id, ttl_seconds in sessions.items():
        pipeline.set(
            RediKeys.revoked_session(session_id), 1, ex=max(ttl_seconds, 1), nx=True
        )
    return sum(1 for added in await pipeline.execute() if added)


async def is_revoked(redis: Redis | None, session_id: str | None) -> bool:
    """Whether this session has ended. A token from before tokens named their
    session has none, and lasts until it expires."""
    if redis is None or session_id is None:
        return False
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            return bool(await redis.exists(RediKeys.revoked_session(session_id)))
    except (RedisError, OSError, TimeoutError):
        logger.warning("Revocation list unavailable, allowing request")
        return False


async def revoked_among(redis: Redis | None, session_ids: set[str]) -> set[str]:
    """Which of these sessions have ended. If Redis fails part way, those found
    so far; the caller is expected to ask again."""
    found: set[str] = set()
    if redis is None:
        return found
    ids = list(session_ids)
    try:
        for start in range(0, len(ids), CHECK_CHUNK):
            chunk = ids[start : start + CHECK_CHUNK]
            async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
                entries = await redis.mget(
                    [RediKeys.revoked_session(session_id) for session_id in chunk]
                )
            found.update(
                session_id
                for session_id, entry in zip(chunk, entries)
                if entry is not None
            )
    except (RedisError, OSError, TimeoutError):
        logger.warning("Revocation list unavailable, sessions not rechecked")
    return found
