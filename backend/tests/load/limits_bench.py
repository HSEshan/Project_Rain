"""What the parts that exist only once can take, without any sockets.

    ingest   messages/s saved: the gateway's own batch code against Postgres,
             from several gateway processes at once
    relay    events/s sent: the worker's own relay, emptying a full outbox into Redis

Each runs inside the container of the service it measures, on a database it
makes and drops itself. From the repository folder:

    docker compose exec -T ws_gateway python - ingest < backend/tests/load/limits_bench.py
    docker compose exec -T rest_api   python - relay  < backend/tests/load/limits_bench.py

`ingest` is closed loop: each process saves its next batch when the last one is
committed. A real gateway does the same, so its batches grow with the load.
"""

import asyncio
import logging
import multiprocessing
import os
import random
import statistics
import sys
import time
from contextlib import asynccontextmanager
from uuid import uuid4

from libs.db import Channel, ChannelMember, ChannelType, OutboxEvent, User
from libs.db.base import Base
from libs.db.session import create_engine, create_session_factory
from libs.event.schema import Event, EventType, TargetType
from libs.logging import setup_logging
from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import URL

ROOMS, ROOM_SIZE = 2500, 20
SECONDS = 4
TEXT = "hey, are we still on for tonight? I can bring the board game"


def url(database: str | None = None) -> URL:
    env = os.environ
    return URL.create(
        "postgresql+asyncpg",
        env["POSTGRES_USER"],
        env["POSTGRES_PASSWORD"],
        env["POSTGRES_HOST"],
        int(env["POSTGRES_PORT"]),
        database or env["POSTGRES_DB"],
    )


@asynccontextmanager
async def scratch():
    name = "limits_" + uuid4().hex
    admin = create_engine(url(), isolation_level="AUTOCOMMIT")
    async with admin.connect() as db:
        await db.exec_driver_sql(f"CREATE DATABASE {name}")
    engine = create_engine(url(name))
    try:
        async with engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        yield name, engine
    finally:
        await engine.dispose()
        async with admin.connect() as db:
            await db.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
        await admin.dispose()


async def seed(engine) -> list[tuple[str, list[str]]]:
    rooms = [
        (str(uuid4()), [str(uuid4()) for _ in range(ROOM_SIZE)]) for _ in range(ROOMS)
    ]
    people = [person for _, members in rooms for person in members]
    async with engine.begin() as db:
        await db.execute(
            insert(User),
            [
                {"id": p, "username": p, "email": f"{p}@loadtest.invalid", "password_hash": "x"}
                for p in people
            ],
        )
        await db.execute(
            insert(Channel),
            [{"id": room, "type": ChannelType.GUILD_TEXT, "name": "bench"} for room, _ in rooms],
        )
        await db.execute(
            insert(ChannelMember),
            [
                {"channel_id": room, "user_id": person, "last_read_seq": 0}
                for room, members in rooms
                for person in members
            ],
        )
        await db.execute(text("ANALYZE"))
    return rooms


def message(rooms) -> Event:
    room, members = random.choice(rooms)
    return Event(
        event_type=EventType.MESSAGE,
        sender_id=random.choice(members),
        target_type=TargetType.CHANNEL,
        target_id=room,
        text=TEXT,
    )


def gateway(database, rooms, batch, start, results):
    """One gateway process, saving batches until time is up."""
    from src.event.event_dispatcher import EventDispatcher

    async def main():
        engine = create_engine(url(database))
        dispatcher = EventDispatcher()
        dispatcher.session_factory = create_session_factory(engine)
        await dispatcher.dispatch_events({EventType.MESSAGE: [message(rooms)]})
        start.wait()
        times, cpu = [], time.process_time()
        end = time.perf_counter() + SECONDS
        while (now := time.perf_counter()) < end:
            await dispatcher.dispatch_events(
                {EventType.MESSAGE: [message(rooms) for _ in range(batch)]}
            )
            times.append((time.perf_counter() - now) * 1000)
        results.put((times, time.process_time() - cpu))
        await engine.dispose()

    random.seed()
    asyncio.run(main())


async def count(engine) -> int:
    async with engine.connect() as db:
        return await db.scalar(select(func.count()).select_from(OutboxEvent))


async def ingest():
    fork = multiprocessing.get_context("fork")
    async with scratch() as (database, engine):
        rooms = await seed(engine)
        await engine.dispose()  # no connection may be shared with a fork
        print("gateways  batch  messages/s  batch p50/p95 ms  python CPU")
        for batch in (1, 10, 50):
            for gateways in (1, 4, 8):
                start, results = fork.Barrier(gateways), fork.Queue()
                before = await count(engine)
                await engine.dispose()
                workers = [
                    fork.Process(target=gateway, args=(database, rooms, batch, start, results))
                    for _ in range(gateways)
                ]
                for worker in workers:
                    worker.start()
                done = [results.get(timeout=60) for _ in workers]
                for worker in workers:
                    worker.join()
                # What Postgres holds, not what was attempted
                saved = await count(engine) - before - gateways
                times = sorted(t for sample, _ in done for t in sample)
                cpu = sum(c for _, c in done) / SECONDS / gateways
                print(
                    f"{gateways:8}  {batch:5}  {saved / SECONDS:10.0f}"
                    f"  {statistics.median(times):7.1f} / {times[int(len(times) * 0.95)]:5.1f}"
                    f"  {cpu:10.0%}",
                    flush=True,
                )


async def relay():
    from src.realtime.publisher import RealtimePublisher
    from src.realtime.relay import BATCH_SIZE, OutboxRelay

    waiting = 20_000
    publisher = RealtimePublisher()
    assert await publisher.connect(), "Redis is not there"
    async with scratch() as (_, engine):
        rooms = [(str(uuid4()), [str(uuid4())]) for _ in range(ROOMS)]
        sender = OutboxRelay(engine, create_session_factory(engine), publisher)
        for _ in range(3):
            async with engine.begin() as db:
                await db.execute(
                    insert(OutboxEvent),
                    [{"payload": message(rooms).model_dump(mode="json")} for _ in range(waiting)],
                )
            started, cpu, batches = time.perf_counter(), time.process_time(), []
            while True:
                now = time.perf_counter()
                if not await sender.send_batch():
                    break
                batches.append((time.perf_counter() - now) * 1000)
            took, cpu = time.perf_counter() - started, time.process_time() - cpu
            print(
                f"{waiting / took:.0f} events/s in batches of {BATCH_SIZE}"
                f" ({statistics.median(batches):.0f} ms each), python CPU {cpu / took:.0%}"
            )
    await publisher.disconnect()


if __name__ == "__main__":
    setup_logging("bench", level=logging.WARNING)
    asyncio.run({"ingest": ingest, "relay": relay}[sys.argv[1]]())
