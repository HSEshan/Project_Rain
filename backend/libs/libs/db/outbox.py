"""Events are saved with the change they describe, and sent afterwards.

Publishing after the commit has a gap: a process that stops between the two has
changed something and told nobody. So the event is a row in the same transaction,
and the relay (`src/realtime/relay.py` in rest_api, run by the `worker` service)
sends it. Both are kept or neither is.

An event can be sent twice, when the relay stops between sending and deleting.
Clients already ignore a second copy (Phase 26 B1).
"""

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from libs.db.models.outbox import OutboxEvent
from libs.event.schema import Event

# The Postgres channel that wakes the relay
NOTIFY_CHANNEL = "outbox"


async def add(db: AsyncSession, *events: Event) -> None:
    """Send these if, and only if, the caller's transaction commits.

    Call it after taking the locks that order the change: rows are sent in id
    order, so two edits of one message go out in the order they were made.
    """
    if not db.in_transaction():
        raise RuntimeError("Outbox events belong to the transaction of their change")
    if not events:
        return
    await db.execute(
        insert(OutboxEvent), [{"payload": e.model_dump(mode="json")} for e in events]
    )
    if db.get_bind().dialect.name == "postgresql":
        # Delivered by Postgres on commit, and not at all on rollback
        await db.execute(select(func.pg_notify(NOTIFY_CHANNEL, "")))
