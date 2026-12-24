import asyncio
from typing import List

import orjson
import structlog
from libs.event.schema import (
    CHANNELS_CHANGED_FLAG,
    Event,
    EventAction,
    EventType,
    TargetType,
)
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.config import AsyncSessionLocal
from src.message.dispatcher import (
    ATTACHMENT_IDS_KEY,
    MessageEventDispatcher,
    connection_failed,
)
from src.redis.redis_manager import RedisManager
from src.websocket.manager import MAX_PENDING_FRAMES, WebsocketManager

logger = structlog.get_logger()
# How long a batch waits for the database, from its first failure. A Postgres
# restart refuses connections at once, so a fixed number of tries ran out early.
DB_RETRY_SECONDS = 15


class EventDispatcher:
    def __init__(self):
        self.redis_manager: RedisManager | None = None
        self.session_factory: AsyncSession = AsyncSessionLocal
        self.message_event_dispatcher = MessageEventDispatcher()
        self.websocket_manager: WebsocketManager | None = None

    def set_redis_manager(self, redis_manager: RedisManager):
        self.redis_manager = redis_manager

    def set_websocket_manager(self, websocket_manager: WebsocketManager):
        self.websocket_manager = websocket_manager

    async def dispatch_events(self, batch: dict[str, list[Event]]):
        if not batch:
            return
        if not self.redis_manager:
            logger.error("Redis manager not set")
            return

        # Keep ownership in this queue turn until the transaction is resolved.
        # Publication is outside the retry loop: Redis may have accepted a prefix.
        uncertain = False
        attempt = 0
        give_up_at = None
        # One last read is reserved for a lost reply to the final write.
        last_read = False
        while True:
            try:
                async with self.session_factory() as session:
                    messages = batch.get(EventType.MESSAGE)
                    if uncertain and messages:
                        recovered = await self.message_event_dispatcher.committed(
                            session, messages
                        )
                        # One transaction covered all surviving rows.
                        if recovered:
                            batch[EventType.MESSAGE] = recovered
                            break
                    if last_read:
                        logger.error("Batch retries exhausted", events=len(messages))
                        return
                    uncertain = False
                    if messages:
                        allowed = await self.message_event_dispatcher.authorized(
                            session, messages
                        )
                        batch[EventType.MESSAGE] = (
                            await self.message_event_dispatcher.dispatch_events(
                                session, allowed
                            )
                        )
                    uncertain = True
                    await session.commit()
                break
            except Exception as exc:
                # Closing the session rolls back any open transaction.
                can_reconcile = uncertain and batch.get(EventType.MESSAGE)
                now = asyncio.get_running_loop().time()
                if give_up_at is None:
                    give_up_at = now + DB_RETRY_SECONDS
                expired = now >= give_up_at
                if not connection_failed(exc) or last_read or (
                    expired and not can_reconcile
                ):
                    logger.exception(
                        "Batch persistence failed", events=sum(map(len, batch.values()))
                    )
                    return
                last_read = expired
                delay = min(0.1 * 2**attempt, 0.5)
                attempt = min(attempt + 1, 10)
                logger.warning("Database unavailable, retrying batch", delay=delay)
                await asyncio.sleep(delay)

        # Claims must be repeatable until commit, but upload requests are private.
        for event in batch.get(EventType.MESSAGE, ()):
            if event.metadata:
                event.metadata.pop(ATTACHMENT_IDS_KEY, None)

        # Push events to Redis streams.
        #
        # Awaited, not fired off with create_task. As a detached task its
        # exceptions went to an unobserved future and were swallowed, so a Redis
        # outage silently dropped every event with nothing in the logs. Awaiting
        # also makes the stall real: if Redis is slow the batch loop slows down
        # with it, which is what backpressure is supposed to look like.
        all_events: List[Event] = []
        for events in batch.values():
            all_events.extend(events)
        try:
            await self.redis_manager.batch_push_events_to_streams(all_events)
        except Exception:
            # The messages are already committed, so this costs live delivery
            # only: clients pick them up on their next fetch or on reconnect.
            logger.exception("Failed to publish batch to Redis", events=len(all_events))

    async def send_events_to_clients(self, events: List[Event]):

        total = failed = 0
        refreshed = set()
        for index, event in enumerate(events):
            # Let ready writers drain even when a single batch exceeds the FIFO.
            if index and index % (MAX_PENDING_FRAMES // 2) == 0:
                await asyncio.sleep(0)
            metadata = event.metadata or {}
            if metadata.get("action") == EventAction.SESSION_REVOKED.value:
                self.websocket_manager.close_session(
                    event.target_id, metadata.get("session_id")
                )
                continue
            if metadata.get(CHANNELS_CHANGED_FLAG):
                user_id = event.target_id
                if user_id not in refreshed:
                    try:
                        await self.websocket_manager.refresh_user_channels(user_id)
                    except Exception:
                        # The periodic membership recheck reconciles missed changes.
                        logger.exception("Channel refresh failed", user_id=user_id)
                    else:
                        refreshed.add(user_id)
            user_ids = self._resolve_recipients(event)
            if not user_ids:
                logger.debug("No recipients on this gateway", event_id=event.event_id)
                continue
            # Serialised once per event, not once per recipient socket:
            # `send_json` would re-encode the same dict for every member of
            # the channel.
            try:
                event_text = orjson.dumps(event.model_dump(mode="json")).decode()
            except Exception:
                # One event that cannot be encoded (orjson refuses integers
                # above 64 bits, which stdlib json allowed) skips only itself.
                # Unguarded, it raised before any send and lost the whole
                # batch, side effects included.
                logger.exception(
                    "Event could not be serialised, skipping it",
                    event_id=event.event_id,
                )
                continue
            for user_id in user_ids:
                sockets = self.websocket_manager.get_client_sockets(user_id)
                if not sockets:
                    logger.debug("Recipient not on this instance", user_id=user_id)
                for socket in sockets:
                    total += 1
                    if not self.websocket_manager.enqueue_frame(socket, event_text):
                        failed += 1

        # Give ready writers a turn without waiting for transport backpressure.
        if total:
            await asyncio.sleep(0)
        if failed:
            logger.warning(f"{failed} / {total} sends failed")
        logger.debug("Delivered", queued=total - failed, failed=failed, total=total)
        return failed == 0

    def _resolve_recipients(self, event: Event) -> List[str]:
        """User-addressed events name their recipient directly; channel-addressed
        ones fan out to whichever members of that channel are on this gateway.

        Reads `target_type` off the event rather than inferring it from the
        event type. An event that predates the field still arrives with it set,
        because `Event` fills it in from `receiver_id` on construction.
        """
        if event.target_type is TargetType.USER:
            return [event.user_id]
        return list(
            self.websocket_manager.user_mapping.get_channel_user_ids(event.channel_id)
        )


event_dispatcher = EventDispatcher()
