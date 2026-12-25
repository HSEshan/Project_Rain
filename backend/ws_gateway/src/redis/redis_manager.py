import asyncio
from typing import List, Sequence

import structlog
from libs.rediskeys import RediKeys
from redis.asyncio import Redis
from sqlalchemy import bindparam, text
from src.database.config import AsyncSessionLocal

logger = structlog.get_logger()

# A Redis that hangs (rather than refusing) must not hang us: without these a
# connect or command blocks forever, before any fail-open path can run
# (review R-L3, 2026-11-30). TimeoutError is a RedisError, which the callers
# already handle as "Redis is unavailable".
REDIS_CONNECT_TIMEOUT_SECONDS = 2
REDIS_SOCKET_TIMEOUT_SECONDS = 5


class RedisManager:
    def __init__(self):
        self.redis: Redis | None = None

    async def connect(self, host: str, port: int, db: int):
        retries = 5
        while retries > 0:
            try:
                self.redis = Redis(
                    host=host,
                    port=port,
                    db=db,
                    socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
                    socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
                )
                await self.redis.ping()
                logger.info("Connected to Redis")
                break
            except Exception as e:
                logger.error(
                    f"Failed to connect to Redis, retries left: {retries}",
                    error=e,
                )
                retries -= 1
                await asyncio.sleep(1)

        if retries == 0:
            logger.critical("Failed to connect to Redis, max retries reached")
            raise Exception("Failed to connect to Redis, max retries reached")

    async def disconnect(self):
        if self.redis:
            await self.redis.aclose()
        logger.info("Disconnected from Redis")

    async def get_user_channel_ids(self, user_id: str) -> List[str]:
        key = RediKeys.user_channels(user_id)
        channel_ids = []
        if await self.redis.exists(key):
            raw_ids = await self.redis.smembers(key)
            if raw_ids:
                channel_ids = [cid.decode() for cid in raw_ids]
                logger.info(f"Redis cache for {user_id}: {channel_ids}")
                return channel_ids

        channel_ids = await self.query_user_channels_from_db(user_id)
        if channel_ids:
            await self.cache_user_channel_ids(user_id, channel_ids)
            logger.info(f"Cached DB channels for {user_id}: {channel_ids}")
        return channel_ids

    async def cache_user_channel_ids(
        self,
        user_id: str,
        channel_ids: List[str],
        ttl: int = 120,
    ):
        key = RediKeys.user_channels(user_id)
        channel_strs = [str(cid) for cid in channel_ids]
        await self.redis.sadd(key, *channel_strs)
        await self.redis.expire(key, ttl)

    async def delete_user_channels(self, *user_ids: str):
        await self.redis.delete(*map(RediKeys.user_channels, user_ids))

    async def query_channels_for_users(
        self, user_ids: Sequence[str]
    ) -> dict[str, List[str]]:
        """Every listed user's channel ids, from Postgres, in one query.

        For the periodic membership recheck: the cache is neither read nor
        written, so a recheck can never put back a membership rest_api has just
        invalidated. A user with no channels maps to an empty list.
        """
        found: dict[str, List[str]] = {str(user_id): [] for user_id in user_ids}
        if not found:
            return found
        sql = text(
            "SELECT user_id, channel_id FROM channel_members WHERE user_id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        async with AsyncSessionLocal() as session:
            result = await session.execute(sql, {"ids": list(found)})
            for user_id, channel_id in result.fetchall():
                found.setdefault(str(user_id), []).append(str(channel_id))
        return found

    async def query_user_channels_from_db(self, user_id: str) -> List[str]:
        async with AsyncSessionLocal() as session:
            sql = text(
                """
            SELECT channel_id
            FROM channel_members
            WHERE user_id = :user_id
            """
            )
            result = await session.execute(sql, {"user_id": user_id})
            rows = result.fetchall()
            return [str(row[0]) for row in rows]
