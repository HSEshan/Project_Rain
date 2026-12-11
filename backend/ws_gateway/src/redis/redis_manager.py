import asyncio
from typing import Iterable, List, Optional, Sequence

import structlog
from libs.event.publisher import EventPublisher
from libs.event.schema import Event
from libs.event.shards import register_shard_count
from libs.rediskeys import RediKeys
from redis.asyncio import Redis
from sqlalchemy import bindparam, text
from src.core.config import settings
from src.database.config import AsyncSessionLocal

logger = structlog.get_logger()

# A Redis that hangs (rather than refusing) must not hang us: without these a
# connect or command blocks forever, before any fail-open path can run
# (review R-L3, 2026-11-30). TimeoutError is a RedisError, which the callers
# already handle as "Redis is unavailable".
REDIS_CONNECT_TIMEOUT_SECONDS = 2
REDIS_SOCKET_TIMEOUT_SECONDS = 5

# Commands per pipeline when writing routes. Routing used to make one round
# trip per channel, and at 10,000 users with 30 channels each a reassert was
# ~310k sequential calls (Phase 23). Chunked so one pipeline never holds a
# reply big enough to approach the socket timeout or stall Redis for others.
ROUTE_PIPELINE_CHUNK = 500


class RedisManager:
    def __init__(self):
        self.redis: Redis | None = None
        self.publisher: EventPublisher | None = None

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
                self.publisher = EventPublisher(self.redis, settings.NUM_SHARDS)
                logger.info("Connected to Redis")
                await register_shard_count(
                    self.redis, "ws_gateway", settings.NUM_SHARDS
                )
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

    async def set_gateway_heartbeat(self, grpc_endpoint: str, ttl: int):
        await self.redis.set(RediKeys.gateway_heartbeat(grpc_endpoint), "1", ex=ttl)

    async def delete_gateway_heartbeat(self, grpc_endpoint: str):
        await self.redis.delete(RediKeys.gateway_heartbeat(grpc_endpoint))

    async def set_user_grpc_endpoint(
        self, user_id: str, grpc_endpoint: str, ttl: int = settings.DEFAULT_TTL_SECONDS
    ):
        await self.redis.setex(RediKeys.user_grpc_endpoint(user_id), ttl, grpc_endpoint)

    async def get_user_grpc_endpoint(self, user_id: str) -> Optional[str]:
        return await self.redis.get(RediKeys.user_grpc_endpoint(user_id))

    async def delete_user_grpc_endpoint(self, user_id: str):
        await self.redis.delete(RediKeys.user_grpc_endpoint(user_id))

    async def add_grpc_endpoint_to_channel(
        self,
        channel_id: str,
        grpc_endpoint: str,
    ):
        key = RediKeys.channel_grpc_endpoints(channel_id)
        await self.redis.sadd(key, grpc_endpoint)

    async def remove_grpc_endpoint_from_channel(
        self, channel_id: str, grpc_endpoint: str
    ):
        # Redis deletes a set when its last member is removed. A separate
        # SCARD + DELETE could land after another gateway's SADD and wipe it.
        key = RediKeys.channel_grpc_endpoints(channel_id)
        await self.redis.srem(key, grpc_endpoint)

    async def _execute_chunked(self, commands: Iterable[tuple]):
        """Run `(method, *args)` commands through non-transactional pipelines
        of at most ROUTE_PIPELINE_CHUNK each, in order.

        Not atomic: if a chunk fails, the commands before it (and possibly part
        of it) have been applied, and the error is raised. Every command sent
        here is an idempotent SADD, SREM or SETEX, so the caller's next pass, or
        its teardown, puts things right; nothing here relies on all-or-nothing.
        """
        pipe = None
        queued = 0
        for method, *args in commands:
            if pipe is None:
                pipe = self.redis.pipeline(transaction=False)
            getattr(pipe, method)(*args)
            queued += 1
            if queued >= ROUTE_PIPELINE_CHUNK:
                await pipe.execute()
                pipe, queued = None, 0
        if pipe is not None:
            await pipe.execute()

    async def add_grpc_endpoint_to_channels(
        self, channel_ids: Iterable[str], grpc_endpoint: str
    ):
        """`add_grpc_endpoint_to_channel` for many channels, pipelined."""
        await self._execute_chunked(
            ("sadd", RediKeys.channel_grpc_endpoints(channel_id), grpc_endpoint)
            for channel_id in channel_ids
        )

    async def remove_grpc_endpoint_from_channels(
        self, channel_ids: Iterable[str], grpc_endpoint: str
    ):
        """`remove_grpc_endpoint_from_channel` for many channels, pipelined.
        SREM only, for the same reason as the single version."""
        await self._execute_chunked(
            ("srem", RediKeys.channel_grpc_endpoints(channel_id), grpc_endpoint)
            for channel_id in channel_ids
        )

    async def write_routes(
        self,
        routes: Sequence[tuple[str, Sequence[str]]],
        grpc_endpoint: str,
        ttl: int,
    ):
        """Write `(user_id, channel_ids)` routes to this gateway, pipelined.

        Per user, the same commands `set_user_grpc_endpoint` and
        `add_grpc_endpoint_to_channel` send, in the same order: the user key
        with SETEX, then one SADD per channel.
        """

        def commands():
            for user_id, channel_ids in routes:
                yield ("setex", RediKeys.user_grpc_endpoint(user_id), ttl, grpc_endpoint)
                for channel_id in channel_ids:
                    yield (
                        "sadd",
                        RediKeys.channel_grpc_endpoints(channel_id),
                        grpc_endpoint,
                    )

        await self._execute_chunked(commands())

    async def add_channel_to_user(self, user_id: str, channel_id: str):
        key = RediKeys.user_channels(user_id)
        await self.redis.sadd(key, str(channel_id))

    async def remove_channel_from_user(self, user_id: str, channel_id: str):
        key = RediKeys.user_channels(user_id)
        await self.redis.srem(key, str(channel_id))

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

    async def delete_user_channels(self, user_id: str):
        key = RediKeys.user_channels(user_id)
        await self.redis.delete(key)

    async def push_event_to_stream(self, event: Event):
        await self.publisher.publish(event)

    async def batch_push_events_to_streams(self, batch: List[Event]):
        await self.publisher.publish_many(batch)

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
