import asyncio
from typing import List

import orjson
import structlog
from libs.db import outbox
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
from src.websocket.manager import MAX_PENDING_FRAMES, WebsocketManager

logger = structlog.get_logger()


def _outgoing(event: Event) -> Event:
    """Without the upload ids the sender asked for, which are nobody else's. A
    copy, because a retry of the batch claims them again."""
    metadata = dict(event.metadata or {})
    metadata.pop(ATTACHMENT_IDS_KEY, None)
    return event.model_copy(update={"metadata": metadata})


# How long a batch waits for the database, from its first failure. A Postgres
# restart refuses connections at once, so a fixed number of tries ran out early.
DB_RETRY_SECONDS = 15


class EventDispatcher:
    def __init__(self):
        self.session_factory: AsyncSession = AsyncSessionLocal
        self.message_event_dispatcher = MessageEventDispatcher()
        self.websocket_manager: WebsocketManager | None = None

    def set_websocket_manager(self, websocket_manager: WebsocketManager):
        self.websocket_manager = websocket_manager

    async def dispatch_events(self, batch: dict[str, list[Event]]):
        if not batch:
            return

        # Keep ownership in this queue turn until the transaction is resolved.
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
                        await outbox.add(
                            session, *map(_outgoing, batch[EventType.MESSAGE])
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

    async def send_events_to_clients(self, events: List[Event]):

        total = failed = 0
        refreshed = False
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
            if metadata.get(CHANNELS_CHANGED_FLAG) and not refreshed:
                refreshed = True
                await self._refresh_memberships(events)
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

    async def _refresh_memberships(self, events: List[Event]) -> None:
        """For everyone the batch names, at the first change in it. All of them
        were committed before any of these events was sent, so one read does."""
        user_ids = {
            event.target_id: None
            for event in events
            if (event.metadata or {}).get(CHANNELS_CHANGED_FLAG)
        }
        if user_ids:
            try:
                await self.websocket_manager.refresh_users(list(user_ids))
            except Exception:
                # The periodic membership recheck reconciles missed changes.
                logger.exception("Channel refresh failed", users=len(user_ids))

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
