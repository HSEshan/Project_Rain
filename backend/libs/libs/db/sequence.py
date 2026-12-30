"""Per-channel sequence numbers.

Every change in a channel gets the next number: 1, 2, 3, ... with no gaps. A
new message takes one (`messages.seq`, and `change_seq` starts equal to it),
and so does every edit and every delete (`change_seq` moves on). That is what
lets a client prove it has missed nothing ("I have up to 41 and just received
43") instead of guessing from timestamps, which two machines' clocks disagree
about.

The counter is `channels.last_seq`. Taking numbers is one
`UPDATE ... SET last_seq = last_seq + n RETURNING last_seq` for the whole batch,
which does three jobs at once:

- **Atomic.** Two writers cannot both read 41 and both write 42. The UPDATE
  takes the channel row's lock, so the second waits for the first to commit
  and then sees 42.
- **Ordered per channel only.** Writers to *different* channels never wait for
  each other; the lock is one row. Contention exists only within a single busy
  channel, which is exactly where ordering has to be decided anyway.
- **Gap-free.** The numbers belong to the caller's transaction. If the insert
  that uses them fails and is rolled back, or its savepoint is, the counter
  rolls back with it and the numbers are handed out again. A gap would look
  like a lost message to every client, forever.

So callers must allocate **inside the same transaction, and the same
savepoint, as the insert**. Allocating first and inserting in a separate
transaction would reintroduce exactly the gaps this exists to prevent.
"""

from collections import Counter
from collections.abc import Iterable

from libs.db.models import Channel
from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession


async def allocate_seqs(
    session: AsyncSession, channel_ids: Iterable[str]
) -> dict[str, list[int]]:
    """Reserve one number per item of `channel_ids`, in the order given.

    `channel_ids` has one entry per change about to be written, so a batch
    of three messages to A and one to B passes `[A, B, A, A]` and gets back
    `{A: [n, n+1, n+2], B: [m]}`. Pop from the front of each list in the same
    order to keep the numbers in arrival order.

    A channel that does not exist, or was deleted, gets no entry. The insert
    for it will fail on its missing number, which is the caller's existing
    error path.
    """
    counts = Counter(str(channel_id) for channel_id in channel_ids)
    if not counts:
        return {}
    ids = sorted(counts)
    if len(ids) > 1:
        # Two batches touching channels A and B would otherwise be able to lock
        # them in opposite orders and deadlock each other. Every writer locks in
        # id order, which makes that impossible. The UPDATE cannot do it itself:
        # it locks rows in whatever order its plan reads them.
        await session.execute(
            select(Channel.id)
            .where(Channel.id.in_(ids), Channel.deleted_at.is_(None))
            .order_by(Channel.id)
            .with_for_update(key_share=True)
        )
    taken = case(*((Channel.id == channel_id, n) for channel_id, n in counts.items()))
    result = await session.execute(
        update(Channel)
        .where(Channel.id.in_(ids), Channel.deleted_at.is_(None))
        .values(last_seq=Channel.last_seq + taken)
        .returning(Channel.id, Channel.last_seq)
    )
    return {
        str(channel_id): list(range(last - counts[str(channel_id)] + 1, last + 1))
        for channel_id, last in result
    }
