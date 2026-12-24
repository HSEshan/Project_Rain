"""Sends what the transactions saved, see `libs.db.outbox`.

One relay sends at a time, whoever holds the advisory lock; a second is a
standby that finds the lock taken. Two sending at once (`SKIP LOCKED`) could put
a later edit out before an earlier one, and one is far faster than the traffic.

A batch is sent and then deleted in one transaction. Redis being down fails the
batch, so the rows stay and go out when it is back. That is this end only: after
a long outage the gateways' routes in Redis have expired, and events sent before
they are written again (30 s) reach nobody, until Phase 26 E replaces routes.
"""

import asyncio
import contextlib

import structlog
from libs.db import OutboxEvent
from libs.db.outbox import NOTIFY_CHANNEL
from libs.event.schema import CHANNELS_CHANGED_FLAG, Event
from libs.rediskeys import RediKeys
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from src.realtime.publisher import RealtimePublisher

logger = structlog.get_logger()

BATCH_SIZE = 500
# A notice sent while nobody was listening is gone, so look anyway
POLL_SECONDS = 1.0
RETRY_SECONDS = 1.0
# Any constant, as long as nothing else in this database takes the same one
RELAY_LOCK = 0x5261696E


class OutboxRelay:
    def __init__(
        self,
        engine: AsyncEngine,
        sessionmaker: async_sessionmaker[AsyncSession],
        publisher: RealtimePublisher,
    ):
        self.engine = engine
        self.sessionmaker = sessionmaker
        self.publisher = publisher
        self._wake = asyncio.Event()

    async def run(self) -> None:
        """Until cancelled. A failure is logged and tried again."""
        async with asyncio.TaskGroup() as group:
            group.create_task(self._listen())
            group.create_task(self._send_forever())

    async def _send_forever(self) -> None:
        while True:
            # Before the read: a row committed during it wakes the next one
            self._wake.clear()
            try:
                if await self.send_batch() == BATCH_SIZE:
                    continue
            except Exception:
                logger.exception("Outbox batch not sent, trying again")
                await asyncio.sleep(RETRY_SECONDS)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)

    async def send_batch(self) -> int:
        """Send the oldest rows. Returns how many, 0 while another relay has them."""
        async with self.sessionmaker() as db, db.begin():
            if not await db.scalar(select(func.pg_try_advisory_xact_lock(RELAY_LOCK))):
                return 0
            rows = (
                await db.execute(
                    select(OutboxEvent.id, OutboxEvent.payload)
                    .order_by(OutboxEvent.id)
                    .limit(BATCH_SIZE)
                )
            ).all()
            if not rows:
                return 0
            await self._send([event for row in rows if (event := _read(row))])
            await db.execute(
                delete(OutboxEvent).where(OutboxEvent.id.in_([row.id for row in rows]))
            )
        return len(rows)

    async def _send(self, events: list[Event]) -> None:
        if not self.publisher.publisher:
            raise ConnectionError("Redis has not been reached yet")
        redis = self.publisher.redis
        # What a gateway reads when the event reaches it has to be true by then
        stale = {
            RediKeys.user_channels(event.target_id)
            for event in events
            if (event.metadata or {}).get(CHANNELS_CHANGED_FLAG)
        }
        if stale:
            await redis.delete(*stale)
        await self.publisher.publisher.publish_many(events)

    async def _listen(self) -> None:
        """Hold one connection that Postgres tells about new rows."""
        while True:
            try:
                async with self.engine.connect() as connection:
                    raw = await connection.get_raw_connection()
                    driver = raw.driver_connection
                    closed = asyncio.Event()
                    driver.add_termination_listener(lambda _: closed.set())
                    await driver.add_listener(NOTIFY_CHANNEL, self._on_notice)
                    try:
                        self._wake.set()
                        await closed.wait()
                    finally:
                        # Never back to the pool, where it would still be listening
                        await connection.invalidate()
            except Exception:
                logger.exception("Outbox listener lost, polling until it is back")
            await asyncio.sleep(RETRY_SECONDS)

    def _on_notice(self, *_args) -> None:
        self._wake.set()


def _read(row) -> Event | None:
    try:
        return Event.model_validate(row.payload)
    except ValidationError:
        # It will never be valid, and everything behind it is waiting
        logger.exception("Outbox row is not an event, dropping it", outbox_id=row.id)
        return None
