"""Per-channel message sequence numbers (`libs.db.allocate_seqs`).

The property every later stage depends on: numbers in a channel run 1, 2, 3
with no gaps and no repeats, whatever else fails. Gap-freedom comes from the
counter living in the caller's transaction, so these tests roll transactions
and savepoints back and check the numbers come back with them.

The full gateway path, a batch with one bad row against real Postgres, is
`backend/tests/e2e/seq_probe.py`.
"""

from libs.db import Channel, ChannelType, allocate_seqs, generate_id
from sqlalchemy import select
from tests.service_db import run, world


async def two_channels(w):
    a, b = await w.user("a"), await w.user("b")
    return await w.channel(ChannelType.DM, a, b), await w.channel(ChannelType.DM, a, b)


async def counter(w, channel_id) -> int:
    return await w.scalar(select(Channel.last_seq).where(Channel.id == channel_id))


def test_numbers_run_per_channel_in_the_order_asked():
    async def scenario():
        async with world() as w:
            first, second = await two_channels(w)
            async with w.session() as db:
                seqs = await allocate_seqs(db, [first, second, first, first])
                await db.commit()
            assert seqs == {first: [1, 2, 3], second: [1]}

            async with w.session() as db:
                more = await allocate_seqs(db, [first])
                await db.commit()
            assert more == {first: [4]}
            assert await counter(w, first) == 4 and await counter(w, second) == 1

    run(scenario())


def test_a_channel_that_does_not_exist_gets_no_numbers():
    async def scenario():
        async with world() as w:
            first, _ = await two_channels(w)
            missing = generate_id()
            async with w.session() as db:
                seqs = await allocate_seqs(db, [missing, first])
                await db.commit()
            assert seqs == {first: [1]}

    run(scenario())


def test_rolled_back_numbers_are_handed_out_again():
    # The whole point: a failed insert must not leave a hole
    async def scenario():
        async with world() as w:
            first, _ = await two_channels(w)
            async with w.session() as db:
                assert await allocate_seqs(db, [first, first]) == {first: [1, 2]}
                await db.rollback()
            async with w.session() as db:
                assert await allocate_seqs(db, [first]) == {first: [1]}
                await db.commit()

    run(scenario())


def test_a_rolled_back_savepoint_returns_only_its_own_numbers():
    # The gateway's per-row retry: each row in its own savepoint
    async def scenario():
        async with world() as w:
            first, _ = await two_channels(w)
            async with w.session() as db:
                async with db.begin():
                    assert await allocate_seqs(db, [first]) == {first: [1]}
                    failed = await db.begin_nested()
                    assert await allocate_seqs(db, [first]) == {first: [2]}
                    await failed.rollback()
                    assert await allocate_seqs(db, [first]) == {first: [2]}
            assert await counter(w, first) == 2

    run(scenario())
