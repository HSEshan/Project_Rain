import asyncio
import contextlib

import structlog
from libs.event.bus import BusPublisher
from libs.event.publisher import EventPublisher
from libs.event.schema import Event
from libs.event.shards import register_shard_count
from libs.rediskeys import RediKeys
from redis.asyncio import Redis
from src.core.config import settings

logger = structlog.get_logger()

# Backoff for reaching Redis when it was not there at boot. Doubles from the
# first to the last, then stays there until Redis answers.
RECONNECT_INITIAL_DELAY_SECONDS = 1.0
RECONNECT_MAX_DELAY_SECONDS = 30.0

# A Redis that hangs (rather than refusing) must not hang a request: without
# these a connect or command blocks forever, before the rate limiter's or the
# publisher's fail-open path can run (review R-L3, 2026-11-30). TimeoutError is
# a RedisError, which those paths already treat as "Redis is unavailable".
REDIS_CONNECT_TIMEOUT_SECONDS = 2
REDIS_SOCKET_TIMEOUT_SECONDS = 5


class RealtimePublisher:
    """How rest_api tells connected clients that something changed.

    REST owns the database; the websocket gateway owns sockets. Rather than
    calling a specific gateway (there may be several), rest_api writes onto the
    same Redis streams the gateway writes to, and event_consumer routes each
    event to whichever gateway holds the recipient.

    Changes to the database do not come through here but through the outbox
    (`libs.db.outbox`), which the relay sends with this connection. `publish` is
    for the end of a session, which must not reach a gateway before the
    revocation list does, and for a call change the database could not save. It
    is best effort: a failure is logged.
    """

    def __init__(self):
        self.redis: Redis | None = None
        self.publisher: EventPublisher | None = None
        self._reconnect_task: asyncio.Task | None = None

    @property
    def available(self) -> bool:
        """Whether Redis was reached. False means events are being dropped and
        rate limits are open (`libs.rate_limit` allows when it has no client)."""
        return self.publisher is not None

    async def start(self):
        """Connect, and if Redis is not there yet keep trying in the background.

        A failed connect at boot used to be final: `redis` stayed None until the
        next restart, so every rate limit failed open and every REST event was
        dropped without another word. Once a client exists redis-py reconnects
        by itself, so only this first connection needs retrying. Startup does
        not wait for it: a missing Redis degrades realtime, it does not stop the
        API from serving, and `/health` reports the degraded state meanwhile.
        """
        if await self.connect():
            return
        self._reconnect_task = asyncio.create_task(self._reconnect_until_up())

    async def connect(self) -> bool:
        """One attempt. True if Redis answered and the publisher is ready."""
        redis = Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
        )
        try:
            await redis.ping()
        except Exception as e:
            logger.warning("Realtime publisher could not reach Redis", error=str(e))
            with contextlib.suppress(Exception):
                await redis.aclose()
            return False

        self.redis = redis
        # The one switch between the two ways to the gateways, which listen to
        # both. rest_api and worker have to agree on it.
        self.publisher = (
            BusPublisher(redis)
            if settings.FANOUT == "pubsub"
            else EventPublisher(redis, settings.NUM_SHARDS)
        )
        logger.info("Realtime publisher connected to Redis")
        # Diagnostics only, and it swallows its own Redis errors
        await register_shard_count(redis, "rest_api", settings.NUM_SHARDS)
        return True

    async def _reconnect_until_up(self):
        delay = RECONNECT_INITIAL_DELAY_SECONDS
        attempts = 1
        while True:
            await asyncio.sleep(delay)
            attempts += 1
            if await self.connect():
                logger.info("Realtime publisher reached Redis", attempts=attempts)
                return
            delay = min(delay * 2, RECONNECT_MAX_DELAY_SECONDS)

    async def disconnect(self):
        if self._reconnect_task:
            self._reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reconnect_task
            self._reconnect_task = None
        if self.redis:
            await self.redis.aclose()
            self.redis = None
            self.publisher = None

    async def publish(self, *events: Event):
        if not self.publisher:
            logger.warning("Realtime publisher unavailable, dropping events")
            return
        try:
            await self.publisher.publish_many(events)
        except Exception:
            logger.exception("Failed to publish events")

    async def invalidate_user_channels(self, *user_ids: str):
        """Drop the gateway's cached membership for these users.

        The gateway caches `user:{id}:channels` for 120s. rest_api is the writer
        of that membership, so it clears the cache; connected users additionally
        get a CHANNELS_CHANGED event so their gateway re-reads immediately.
        """
        if not self.redis or not user_ids:
            return
        try:
            await self.redis.delete(
                *[RediKeys.user_channels(str(user_id)) for user_id in user_ids]
            )
        except Exception:
            logger.exception("Failed to invalidate user channel cache")


realtime_publisher = RealtimePublisher()
