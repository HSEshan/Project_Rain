from typing import List

import structlog
from asyncpg import InternalClientError
from libs.db import Attachment, Channel, ChannelMember, Message, allocate_seqs
from libs.event.schema import CHANGE_SEQ_KEY, SEQ_KEY, Event
from libs.media import PENDING_DELETE, media_url
from sqlalchemy import insert, select, update
from sqlalchemy.exc import DBAPIError, DisconnectionError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger()

# Set by the websocket route from the client's frame, read here, and replaced
# with ATTACHMENTS_KEY before the event is published. Clients never see it.
ATTACHMENT_IDS_KEY = "attachment_ids"
# What recipients get: the attachments that were actually claimed, as the same
# objects message history returns.
ATTACHMENTS_KEY = "attachments"


def connection_failed(exc: Exception) -> bool:
    # InternalClientError is the pool's ping meeting a connection that the server
    # dropped halfway through a reply. SQLAlchemy lets it through unwrapped.
    if isinstance(
        exc, (OSError, DisconnectionError, PoolTimeout, InternalClientError)
    ):
        return True
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    original = getattr(exc, "orig", exc)
    code = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if code:
        return code.startswith("08") or code in (
            "53300",  # too many connections
            "57P01",  # shutting down
            "57P02",
            "57P03",  # starting up
            # Not the connection, but the same remedy: the whole batch again.
            # Ids are the client's, so two batches can wait on each other's.
            "40P01",  # deadlock
        )
    return isinstance(exc, OperationalError) or isinstance(original, OSError)


class MessageEventDispatcher:

    async def committed(self, session: AsyncSession, events: List[Event]) -> List[Event]:
        # Wait for an ambiguous COMMIT on the allocator's locks. A separate
        # READ COMMITTED statement then sees its outcome, even if it was slow.
        await session.execute(
            select(Channel.id)
            .where(Channel.id.in_({e.channel_id for e in events}))
            .order_by(Channel.id)
            .with_for_update()
        )
        rows = await session.execute(
            select(Message.id, Message.seq, Message.change_seq).where(
                Message.id.in_([e.event_id for e in events])
            )
        )
        stored = {str(key): (seq, change) for key, seq, change in rows}
        recovered = []
        for event in events:
            if str(event.event_id) in stored:
                seq, change = stored[str(event.event_id)]
                event.metadata.update({SEQ_KEY: seq, CHANGE_SEQ_KEY: change})
                recovered.append(event)
        return recovered

    async def authorized(
        self, session: AsyncSession, events: List[Event]
    ) -> List[Event]:
        """The events whose sender is a member of the channel they address.

        Nothing checked this until 2026-11-04: any signed-in user could post into
        any conversation whose channel id they knew, and it was stored and
        delivered as if they belonged there.

        Against Postgres rather than the gateway's mapping, because that mapping
        is a routing cache: someone removed from a guild would keep their voice
        there until the event reached this instance. One query per batch rather
        than one per message, so the cost does not scale with traffic.

        The rest are dropped, not failed. Failing would roll back everyone else's
        messages in the batch, which is a denial of service with extra steps.
        """
        rows = await session.execute(
            select(ChannelMember.channel_id, ChannelMember.user_id).where(
                ChannelMember.channel_id.in_({e.channel_id for e in events}),
                ChannelMember.user_id.in_({e.sender_id for e in events}),
            )
        )
        members = {(str(channel_id), str(user_id)) for channel_id, user_id in rows}
        allowed = [e for e in events if (e.channel_id, str(e.sender_id)) in members]
        if len(allowed) < len(events):
            logger.warning(
                "Dropped messages from non-members",
                dropped=len(events) - len(allowed),
            )
        return allowed

    async def unsaved(self, session: AsyncSession, events: List[Event]) -> List[Event]:
        """Without the ones already stored, or here twice.

        A client that lost its connection sends again whatever it never saw come
        back, and some of that had been stored. Whoever missed it catches up from
        the change numbers, so there is nothing more to do for it. One still being
        stored by another gateway is not seen here and fails its insert instead.
        """
        rows = await session.scalars(
            select(Message.id).where(Message.id.in_([e.event_id for e in events]))
        )
        seen = {str(id_) for id_ in rows}
        new = []
        for event in events:
            if event.event_id not in seen:
                seen.add(event.event_id)
                new.append(event)
        return new

    async def _insert(self, session: AsyncSession, events: List[Event]) -> None:
        """Number and insert `events`. Always called inside a savepoint.

        The numbers are taken here, not by the caller, so that they sit in the
        same savepoint as the rows: when one row fails and its savepoint rolls
        back, its number goes back too, and the next message gets it. Numbers
        follow the order of `events`, which is arrival order.
        """
        # `.channel_id` asserts the event is channel-addressed rather than
        # trusting the raw id: a user-addressed event reaching here would
        # otherwise write a row whose channel_id is a user id
        seqs = await allocate_seqs(session, [e.channel_id for e in events])
        rows = []
        for e in events:
            # No entry means the channel is gone; the row then fails for
            # want of a number and takes the per-event path below
            seq = seqs[e.channel_id].pop(0) if e.channel_id in seqs else None
            rows.append(
                {
                    "id": e.event_id,
                    "sender_id": e.sender_id,
                    "channel_id": e.channel_id,
                    "content": e.text,
                    "seq": seq,
                    "change_seq": seq,
                }
            )
            # Recipients get the numbers with the message. Written on every
            # attempt, so a retry after a failed batch overwrites the numbers
            # the rolled-back attempt had taken.
            e.metadata = {**(e.metadata or {}), SEQ_KEY: seq, CHANGE_SEQ_KEY: seq}
        await session.execute(insert(Message), rows)

    async def _insert_isolated(
        self, session: AsyncSession, events: List[Event]
    ) -> List[Event]:
        """Insert the batch, losing only the rows that cannot go in.

        One statement is the fast path and almost always the only one. If it fails,
        each event is retried in its own savepoint. Everyone's messages share this
        transaction, so without this one bad row costs all of them, for good: they
        have not been persisted anywhere else. Ingest and `authorized` reject what
        can be seen coming; this is for what cannot, such as a channel deleted
        between the membership check and the insert.
        """
        try:
            async with session.begin_nested():
                await self._insert(session, events)
            return events
        except DBAPIError as exc:
            if connection_failed(exc):
                raise
            logger.warning("Batch insert failed, retrying per event", events=len(events))

        # Retried in channel order, the same order `allocate_seqs` locks in. Each
        # released savepoint keeps its channel's lock until the outer commit, so
        # arrival order ([B, A]) would hold B while waiting on A, and could
        # deadlock with another gateway's batch that holds A and wants B. The
        # sort is stable, so each channel's messages keep their arrival order,
        # and with it their numbering order.
        stored = set()
        for event in sorted(events, key=lambda e: str(e.channel_id)):
            try:
                async with session.begin_nested():
                    await self._insert(session, [event])
                stored.add(id(event))
            except DBAPIError as exc:
                if connection_failed(exc):
                    raise
                logger.warning("Dropped a message that could not be stored")
        return [event for event in events if id(event) in stored]

    async def dispatch_events(
        self, session: AsyncSession, events: List[Event]
    ) -> List[Event]:
        """Store the events, and return the ones that were."""
        # An insert of no rows is not a no-op: it writes one row of defaults, and
        # fails. `authorized` can drop everything, and so can `unsaved`.
        if not events or not (events := await self.unsaved(session, events)):
            return []
        inserted = await self._insert_isolated(session, events)
        # After the insert, in the same transaction: the attachment rows point
        # at the message, so it has to exist first, and a rollback of the batch
        # un-claims them along with it.
        for event in inserted:
            await self._claim_attachments(session, event)
        logger.debug("Message events dispatched", count=len(inserted))
        return inserted

    async def _claim_attachments(self, session: AsyncSession, event: Event):
        """Link the sender's uploads to this message, and tell recipients about them.

        An id is only claimed if it belongs to the sender and no message has it
        yet. The ids came from a client, so this is the authorisation: without
        the uploader check, anyone who saw an attachment id could attach
        someone else's image to their own message; without the null check, one
        upload could be moved from message to message. Ids that fail either
        check are dropped rather than failing the message, which still sends.

        One UPDATE per id (at most MAX_ATTACHMENTS_PER_MESSAGE) because each
        gets its own position, and the order the client listed them in is the
        order the gallery shows.
        """
        requested = (event.metadata or {}).get(ATTACHMENT_IDS_KEY) or []
        if not requested:
            return

        claimed = []
        for position, attachment_id in enumerate(requested):
            result = await session.execute(
                update(Attachment)
                .where(
                    Attachment.id == attachment_id,
                    Attachment.uploader_id == event.sender_id,
                    Attachment.message_id.is_(None),
                    Attachment.position != PENDING_DELETE,
                )
                .values(message_id=event.event_id, position=position)
                .returning(
                    Attachment.id,
                    Attachment.key,
                    Attachment.content_type,
                    Attachment.width,
                    Attachment.height,
                    Attachment.size_bytes,
                )
            )
            row = result.first()
            if row is None:
                continue
            claimed.append(
                {
                    "id": str(row.id),
                    "url": media_url(row.key),
                    "content_type": row.content_type,
                    "width": row.width,
                    "height": row.height,
                    "size_bytes": row.size_bytes,
                }
            )

        if len(claimed) < len(requested):
            logger.warning(
                "Some attachments were not claimable",
                requested=len(requested),
                claimed=len(claimed),
                message_id=event.event_id,
            )
        event.metadata = {**(event.metadata or {}), ATTACHMENTS_KEY: claimed}
