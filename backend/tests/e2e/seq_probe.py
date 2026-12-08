"""Message sequence numbers have no gaps, even when a row fails.

Runs inside the ws_gateway container, driven by `smoke.py`, like the other
probes, because it calls the gateway's own insert path against the real
Postgres: the guarantee lives in savepoint behaviour, which a fake database
cannot show. Takes the fixture JSON as argv[1].

Everything happens inside one transaction that is rolled back at the end, so
the probe leaves no rows and does not move the channel's counter.
"""

import asyncio
import json
import sys

sys.path.insert(0, "/app")

from libs.db import Channel, Message  # noqa: E402
from libs.event.schema import Event, EventType, TargetType  # noqa: E402
from sqlalchemy import select  # noqa: E402
from src.database.config import AsyncSessionLocal  # noqa: E402
from src.message.dispatcher import MessageEventDispatcher  # noqa: E402

ctx = json.loads(sys.argv[1])
CHANNEL, SENDER = ctx["channel_id"], ctx["sender_id"]
failures = 0


def report(name, ok, detail=""):
    global failures
    if ok:
        print(f"  PASS  {name}")
    else:
        failures += 1
        print(f"  FAIL  {name} {detail}")


def message(text, event_id=None):
    return Event(
        event_type=EventType.MESSAGE,
        sender_id=SENDER,
        target_type=TargetType.CHANNEL,
        target_id=CHANNEL,
        text=text,
        **({"event_id": event_id} if event_id else {}),
    )


async def main():
    dispatcher = MessageEventDispatcher()
    async with AsyncSessionLocal() as session:
        transaction = await session.begin()
        try:
            last_seq = select(Channel.last_seq).where(Channel.id == CHANNEL)
            start = (await session.execute(last_seq)).scalar_one()

            first = message("first")
            await dispatcher._insert_isolated(session, [first])

            # The middle event reuses the first one's id, so the batch fails as
            # one statement and is retried row by row. The duplicate takes a
            # number in its savepoint and fails; the number must come back.
            batch = [message("before"), message("duplicate", first.event_id), message("after")]
            stored = await dispatcher._insert_isolated(session, batch)
            report(
                "a batch with one bad row stores the others",
                [e.text for e in stored] == ["before", "after"],
                str([e.text for e in stored]),
            )

            rows = await session.execute(
                select(Message.content, Message.seq)
                .where(Message.channel_id == CHANNEL, Message.seq > start)
                .order_by(Message.seq)
            )
            numbered = [(content, seq - start) for content, seq in rows]
            report(
                "the failed row's number is handed to the next message, no gap",
                numbered == [("first", 1), ("before", 2), ("after", 3)],
                str(numbered),
            )
            changes = await session.execute(
                select(Message.change_seq)
                .where(Message.channel_id == CHANNEL, Message.seq > start)
                .order_by(Message.seq)
            )
            report(
                "a new message's change number is its own number",
                [n - start for n in changes.scalars()] == [1, 2, 3],
            )
            report(
                "and the stored events carry both to recipients",
                [(e.metadata["seq"] - start, e.metadata["change_seq"] - start) for e in stored]
                == [(2, 2), (3, 3)],
                str([e.metadata for e in stored]),
            )
            end = (await session.execute(last_seq)).scalar_one()
            report("the channel counter ends on the last number used", end - start == 3, str(end - start))
        finally:
            await transaction.rollback()


asyncio.run(main())
sys.exit(1 if failures else 0)
