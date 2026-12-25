"""The outbox on a real Postgres: nothing lost, and in order."""

import asyncio
from contextlib import asynccontextmanager, suppress

import pytest
from libs.db import OutboxEvent, User, outbox
from libs.event.schema import Event, EventType, TargetType
from libs.rediskeys import RediKeys
from sqlalchemy import select, text
from src.realtime import events, relay
from src.realtime.relay import OutboxRelay
from src.user.service import UserService
from tests.service_db import run
from tests.test_membership_races_postgres import pytestmark, scratch  # noqa: F401


class Bus:
    """The publisher and its Redis, and everything done to them in order."""

    def __init__(self):
        self.redis = self.publisher = self
        self.log = []
        self.down = False
        self.arrived = asyncio.Event()

    async def publish_many(self, sent):
        await asyncio.sleep(0)
        if self.down:
            raise ConnectionError("Redis is down")
        self.log.extend(sent)
        self.arrived.set()

    async def delete(self, *keys):
        self.log.extend(("delete", key) for key in keys)

    def texts(self):
        return [e.text for e in self.log if isinstance(e, Event)]


def message(channel_id, number):
    return Event(
        event_type=EventType.MESSAGE,
        sender_id=channel_id,
        target_type=TargetType.CHANNEL,
        target_id=channel_id,
        text=str(number),
    )


async def save(w, *batch):
    async with w.session() as db, db.begin():
        await outbox.add(db, *batch)


def relay_for(w, bus):
    return OutboxRelay(w.engine, w.sessions, bus)


@asynccontextmanager
async def running(*relays):
    tasks = [asyncio.create_task(r.run()) for r in relays]
    try:
        yield tasks
    finally:
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


async def left(w):
    return len(await w.scalars(select(OutboxEvent.id)))


def test_only_what_was_committed_is_sent():
    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            async with w.session() as db:
                await db.execute(text("SELECT 1"))
                await outbox.add(db, message(user.id, "rolled back"))
                await db.rollback()
            await save(w, message(user.id, "kept"))
            assert await relay_for(w, bus).send_batch() == 1
            assert bus.texts() == ["kept"]
            assert await left(w) == 0

    run(scenario())


def test_an_event_needs_the_transaction_of_its_change():
    async def scenario():
        async with scratch() as w:
            user = await w.user("alice")
            async with w.session() as db:
                with pytest.raises(RuntimeError):
                    await outbox.add(db, message(user.id, "x"))

    run(scenario())


def test_events_wait_while_redis_is_down(monkeypatch):
    monkeypatch.setattr(relay, "RETRY_SECONDS", 0.02)

    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            bus.down = True
            async with running(relay_for(w, bus)):
                for number in range(5):
                    await save(w, message(user.id, number))
                await asyncio.sleep(0.2)
                assert bus.log == [] and await left(w) == 5
                bus.down = False
                await asyncio.wait_for(bus.arrived.wait(), 5)
            assert bus.texts() == list("01234")

    run(scenario())


def test_a_relay_that_dies_after_sending_sends_again():
    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            await save(w, message(user.id, "once"))
            dying = relay_for(w, bus)
            send = dying._send

            async def send_then_die(batch):
                await send(batch)
                raise asyncio.CancelledError

            dying._send = send_then_die
            with pytest.raises(asyncio.CancelledError):
                await dying.send_batch()
            assert await left(w) == 1
            await relay_for(w, bus).send_batch()
            assert bus.texts() == ["once", "once"]
            assert await left(w) == 0

    run(scenario())


def test_two_relays_keep_the_order_and_send_once(monkeypatch):
    monkeypatch.setattr(relay, "BATCH_SIZE", 7)
    monkeypatch.setattr(relay, "POLL_SECONDS", 0.05)

    async def scenario():
        async with scratch() as w:
            people, bus = [await w.user(f"user{i}") for i in range(4)], Bus()

            async def write(user):
                for number in range(50):
                    # The lock a real change takes, so commits are in this order
                    async with w.session() as db, db.begin():
                        await db.execute(
                            select(User.id).where(User.id == user.id).with_for_update()
                        )
                        await outbox.add(db, message(user.id, number))

            async with running(relay_for(w, bus), relay_for(w, bus)):
                # Two writers each, racing
                await asyncio.gather(*(write(user) for user in people))
                async with asyncio.timeout(10):
                    # Until the last delete commits: a relay stopped between
                    # sending and that leaves its rows to be sent again
                    while await left(w):
                        await asyncio.sleep(0.02)
            for user in people:
                got = [e.text for e in bus.log if e.target_id == str(user.id)]
                assert got == [str(n) for n in range(50)]

    run(scenario())


def test_a_notice_wakes_the_relay_long_before_the_poll(monkeypatch):
    monkeypatch.setattr(relay, "POLL_SECONDS", 60)

    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            async with running(relay_for(w, bus)):
                await asyncio.sleep(0.5)
                await save(w, message(user.id, "hello"))
                await asyncio.wait_for(bus.arrived.wait(), 2)

    run(scenario())


def test_a_lost_listener_comes_back(monkeypatch):
    monkeypatch.setattr(relay, "POLL_SECONDS", 60)
    monkeypatch.setattr(relay, "RETRY_SECONDS", 0.05)

    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            async with running(relay_for(w, bus)):
                await asyncio.sleep(0.5)
                async with w.session() as db:
                    ended = await db.scalar(
                        text(
                            "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
                            " WHERE datname = current_database() AND pid <> pg_backend_pid()"
                            " AND query LIKE 'LISTEN%'"
                        )
                    )
                assert ended == 1
                await asyncio.sleep(0.5)
                await save(w, message(user.id, "hello"))
                await asyncio.wait_for(bus.arrived.wait(), 2)

    run(scenario())


def test_what_the_gateway_reads_is_true_before_the_event_arrives():
    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            moved = events.channels_changed(actor_id=user.id, to_user_id=user.id, text="moved")
            await save(w, moved)
            await relay_for(w, bus).send_batch()
            assert bus.log[0] == ("delete", RediKeys.user_channels(str(user.id)))
            assert bus.log[1].event_id == moved.event_id and len(bus.log) == 2

    run(scenario())


def test_a_row_that_is_not_an_event_does_not_block_the_rest():
    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            async with w.session() as db, db.begin():
                db.add(OutboxEvent(payload={"nonsense": True}))
            await save(w, message(user.id, "fine"))
            assert await relay_for(w, bus).send_batch() == 2
            assert bus.texts() == ["fine"] and await left(w) == 0

    run(scenario())


def test_the_last_avatar_event_is_the_last_avatar(monkeypatch):
    async def keep(keys):
        pass

    monkeypatch.setattr("src.user.service.delete_quietly", keep)

    async def scenario():
        async with scratch() as w:
            user, bus = await w.user("alice"), Bus()
            async with w.session() as db:
                service = UserService(db)
                audience, clearing = service._people_who_see, None

                async def while_another_tab_clears_it(user_id):
                    nonlocal clearing
                    clearing = asyncio.create_task(
                        w.call(UserService, "clear_avatar", user_id)
                    )
                    await asyncio.sleep(0.3)
                    assert not clearing.done()
                    return await audience(user_id)

                monkeypatch.setattr(service, "_people_who_see", while_another_tab_clears_it)
                await service._swap_avatar(user.id, "first")
                await clearing
            assert await w.scalar(select(User.avatar_key)) is None
            await relay_for(w, bus).send_batch()
            urls = [e.metadata["avatar_url"] for e in bus.log]
            assert len(urls) == 2 and urls[0] and urls[1] is None

    run(scenario())
