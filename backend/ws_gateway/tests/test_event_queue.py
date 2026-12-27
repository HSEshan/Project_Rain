"""The gateway's batch accumulator: nothing lost, nothing unbounded.

Recreates the Phase 11 harness (2026-08-24), which lived in a session scratch
directory and was lost. Two of the five silent-loss bugs fixed that day were in
this file:

- the accumulator was dispatched as a copy and *cleared afterwards*, so anything
  a client sent during the dispatch was wiped without ever being dispatched;
- it was unbounded, so a stalled Postgres let the process grow until it died.

The dispatcher here is a fake that records what it was given and can be made
slow, blocked, or failing. No database, no Redis.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from libs.event.schema import Event, EventType, TargetType  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.event import event_queue as event_queue_module  # noqa: E402
from src.event.event_queue import EventQueue  # noqa: E402

CHANNEL = str(uuid4())
SENDER = str(uuid4())


def message(n: int) -> Event:
    return Event(
        event_type=EventType.MESSAGE,
        sender_id=SENDER,
        target_type=TargetType.CHANNEL,
        target_id=CHANNEL,
        text=str(n),
    )


class RecordingDispatcher:
    """Stands in for MessageEventDispatcher. Records every event it is handed."""

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.dispatched: list[str] = []
        self.in_flight = False
        self.calls = 0
        self.fail_first = False
        self.gate: asyncio.Event | None = None

    async def dispatch_events(self, batch):
        self.calls += 1
        self.in_flight = True
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.fail_first and self.calls == 1:
                raise RuntimeError("simulated Postgres failure")
            for events in batch.values():
                self.dispatched.extend(event.text for event in events)
        finally:
            self.in_flight = False


class QueueTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # A 1ms interval and a dispatch slower than it, which is production's
        # shape: a Postgres round trip is far longer than the batch interval.
        self.patches = [
            mock.patch.object(settings, "BATCH_INTERVAL_MS", 1),
            mock.patch.object(settings, "BATCH_SIZE", 50),
            mock.patch.object(settings, "MAX_PENDING_EVENTS", 10_000),
        ]
        for patch in self.patches:
            patch.start()
        self.queue = EventQueue()

    async def asyncTearDown(self):
        await self.queue.stop_batch_processor()
        for patch in reversed(self.patches):
            patch.stop()

    async def start(self, dispatcher):
        self.queue.set_event_dispatcher(dispatcher)
        await self.queue.start_batch_processor()

    async def drain(self, dispatcher, expected: int, timeout: float = 5.0):
        async with asyncio.timeout(timeout):
            while len(dispatcher.dispatched) < expected or dispatcher.in_flight:
                await asyncio.sleep(0.005)


class NothingIsLost(QueueTest):
    async def test_events_sent_during_a_dispatch_are_dispatched(self):
        dispatcher = RecordingDispatcher(delay=0.003)
        await self.start(dispatcher)

        sent_during_dispatch = 0
        for n in range(300):
            if dispatcher.in_flight:
                sent_during_dispatch += 1
            await self.queue.enqueue_event(message(n))
            await asyncio.sleep(0.001)

        await self.drain(dispatcher, 300)

        # The precondition the old bug needed. Without it this test proves nothing.
        self.assertGreater(sent_during_dispatch, 0)
        self.assertEqual(sorted(dispatcher.dispatched, key=int), [str(n) for n in range(300)])

    async def test_order_is_kept_within_the_gateway(self):
        dispatcher = RecordingDispatcher(delay=0.002)
        await self.start(dispatcher)

        for n in range(100):
            await self.queue.enqueue_event(message(n))
            await asyncio.sleep(0.0005)
        await self.drain(dispatcher, 100)

        self.assertEqual(dispatcher.dispatched, [str(n) for n in range(100)])

    async def test_the_loop_survives_a_failed_batch(self):
        dispatcher = RecordingDispatcher()
        dispatcher.fail_first = True
        await self.start(dispatcher)

        await self.queue.enqueue_event(message(0))
        async with asyncio.timeout(2):
            while dispatcher.calls < 1:
                await asyncio.sleep(0.005)

        await self.queue.enqueue_event(message(1))
        await self.drain(dispatcher, 1)

        # The failed batch is the dispatcher's to handle (it rolls back and drops
        # what it could not store); what matters here is that the next one runs.
        self.assertEqual(dispatcher.dispatched, ["1"])


class Idle(QueueTest):
    async def test_an_empty_queue_sleeps_until_something_arrives(self):
        dispatcher = RecordingDispatcher()
        real_sleep, naps = asyncio.sleep, 0

        async def counted(seconds):
            nonlocal naps
            naps += 1
            await real_sleep(seconds)

        with mock.patch.object(event_queue_module.asyncio, "sleep", counted):
            await self.start(dispatcher)
            await real_sleep(0.1)
            self.assertEqual(naps, 0, "an idle gateway must not poll its queue")

            # And again after a batch, not only the first time
            for n in range(2):
                await self.queue.enqueue_event(message(n))
                async with asyncio.timeout(1):
                    while len(dispatcher.dispatched) <= n:
                        await real_sleep(0.001)
                naps = 0
                await real_sleep(0.1)
                self.assertEqual(naps, 0)

    async def test_an_idle_queue_stops_at_once(self):
        await self.start(RecordingDispatcher())
        await asyncio.sleep(0.02)
        with mock.patch.object(event_queue_module, "logger") as log:
            await asyncio.wait_for(self.queue.stop_batch_processor(), 1)
            log.error.assert_not_called()


class Backpressure(QueueTest):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.limit = mock.patch.object(settings, "MAX_PENDING_EVENTS", 5)
        self.limit.start()
        self.timeout = mock.patch.object(
            event_queue_module, "BACKPRESSURE_TIMEOUT_SECONDS", 0.3
        )
        self.timeout.start()

    async def asyncTearDown(self):
        self.timeout.stop()
        self.limit.stop()
        await super().asyncTearDown()

    async def wedge(self):
        """Start the loop, let it take one batch, and block it inside the dispatch."""
        dispatcher = RecordingDispatcher()
        dispatcher.gate = asyncio.Event()
        await self.start(dispatcher)
        await self.queue.enqueue_event(message(-1))
        async with asyncio.timeout(2):
            while not dispatcher.in_flight:
                await asyncio.sleep(0.005)
        return dispatcher

    async def test_the_buffer_never_grows_past_its_limit(self):
        await self.wedge()
        for n in range(4):
            await self.queue.enqueue_event(message(n))

        with self.assertRaises(RuntimeError):
            await self.queue.enqueue_event(message(4))
        self.assertEqual(self.queue.batch_size, 4)

    async def test_a_waiting_producer_goes_through_once_it_drains(self):
        dispatcher = await self.wedge()
        for n in range(4):
            await self.queue.enqueue_event(message(n))

        waiting = asyncio.create_task(self.queue.enqueue_event(message(4)))
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done(), "a full buffer must make the producer wait")

        dispatcher.gate.set()
        await asyncio.wait_for(waiting, timeout=1)
        await self.drain(dispatcher, 6)

        self.assertEqual(sorted(dispatcher.dispatched, key=int), [str(n) for n in range(-1, 5)])


class ReliabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.queue = EventQueue()
        self.dispatcher = RecordingDispatcher()
        self.queue.set_event_dispatcher(self.dispatcher)
        await self.queue.start_batch_processor()
        self.addAsyncCleanup(self.queue.stop_batch_processor)

    async def test_pending(self):
        await self.queue.enqueue_event(message(1))
        await self.queue.stop_batch_processor()
        self.assertEqual(self.dispatcher.dispatched, ["1"])

    async def block(self):
        self.dispatcher.gate = asyncio.Event()
        await self.queue.enqueue_event(message(1))
        async with asyncio.timeout(1):
            while not self.dispatcher.in_flight:
                await asyncio.sleep(0.001)
        await self.queue.enqueue_event(message(2))

    async def test_in_flight(self):
        await self.block()
        asyncio.get_running_loop().call_later(0.02, self.dispatcher.gate.set)
        await self.queue.stop_batch_processor()
        self.assertEqual(self.dispatcher.dispatched, ["1", "2"])

    async def test_deadline(self):
        await self.block()
        with mock.patch.object(event_queue_module, "DRAIN_SECONDS", 0.02, create=True), \
                mock.patch.object(event_queue_module, "logger") as log:
            await asyncio.wait_for(self.queue.stop_batch_processor(), 0.5)
            log.error.assert_called_once_with(mock.ANY, events=2)

    async def exercise_retry(self, lost_reply):
        from libs.event.schema import SEQ_KEY
        from src.event.event_dispatcher import EventDispatcher

        dispatcher = EventDispatcher()
        self.queue.set_event_dispatcher(dispatcher)
        first, second, newer = message(1), message(2), message(3)
        stored = {}
        attempts = 0
        published = []
        done = asyncio.Event()

        async def save(session, *events):
            session.outbox = [(e.text, e.metadata[SEQ_KEY]) for e in events]


        def session_factory():
            nonlocal attempts
            attempts += 1
            session = mock.AsyncMock()
            session.__aenter__.return_value = session
            pending = []

            async def execute(query):
                return [(key, seq, seq) for key, seq in stored.items()]

            async def commit():
                if attempts == 1:
                    await self.queue.enqueue_event(newer)
                if lost_reply or attempts > 2:
                    for event in pending:
                        self.assertNotIn(str(event.event_id), stored)
                        stored[str(event.event_id)] = event.metadata[SEQ_KEY]
                    published.extend(session.outbox)
                    if newer in pending:
                        done.set()
                    for event in pending:
                        if attempts == 1:
                            event.metadata[SEQ_KEY] = -1
                if attempts == 1 or (attempts == 2 and not lost_reply):
                    raise ConnectionError()

            session.execute.side_effect = execute
            session.commit.side_effect = commit
            session.pending = pending
            return session

        async def persist(session, events):
            for event in events:
                event.metadata = {SEQ_KEY: len(stored) + len(session.pending) + 1}
                session.pending.append(event)
            return events

        dispatcher.session_factory = session_factory
        dispatcher.message_event_dispatcher.authorized = mock.AsyncMock(
            side_effect=lambda session, events: events
        )
        dispatcher.message_event_dispatcher.dispatch_events = persist
        with mock.patch("src.event.event_dispatcher.outbox.add", save):
            await self.queue.enqueue_event(first)
            await self.queue.enqueue_event(second)
            await asyncio.wait_for(done.wait(), 2)
        self.assertEqual(published, [("1", 1), ("2", 2), ("3", 3)])
        self.assertEqual(len(stored), 3)
        if not lost_reply:
            self.assertEqual(attempts, 4)

    def test_upload_ids_are_not_sent_on_and_survive_a_retry(self):
        from src.event.event_dispatcher import _outgoing
        from src.message.dispatcher import ATTACHMENT_IDS_KEY

        event = message(1)
        event.metadata = {ATTACHMENT_IDS_KEY: ["a"], "seq": 1}
        self.assertEqual(_outgoing(event).metadata, {"seq": 1})
        self.assertEqual(event.metadata[ATTACHMENT_IDS_KEY], ["a"])

    async def test_lost_reply(self):
        await self.exercise_retry(True)

    async def test_third_attempt(self):
        await self.exercise_retry(False)

    async def test_one_stored_elsewhere_does_not_mean_the_batch_was(self):
        """A commit failed. Meanwhile one sender sent their message again, through
        another gateway, which stored it. The others' are not stored yet."""
        from src.event.event_dispatcher import EventDispatcher

        dispatcher = EventDispatcher()
        theirs, waiting = message(1), message(2)
        elsewhere, stored = {theirs.event_id}, []
        session = mock.AsyncMock()
        session.__aenter__.return_value = session
        session.commit.side_effect = [ConnectionError(), None]

        async def committed(_session, events):
            return [e for e in events if e.event_id in elsewhere]

        async def store(_session, events):
            stored[:] = [e for e in events if session.commit.await_count == 0
                         or e.event_id not in elsewhere]
            return list(stored)

        dispatcher.session_factory = lambda: session
        messages = dispatcher.message_event_dispatcher
        with mock.patch.object(messages, "committed", committed), \
                mock.patch.object(messages, "authorized", side_effect=lambda _s, e: e), \
                mock.patch.object(messages, "dispatch_events", store), \
                mock.patch("src.event.event_dispatcher.outbox.add", mock.AsyncMock()):
            await dispatcher.dispatch_events({EventType.MESSAGE: [theirs, waiting]})
        self.assertEqual(session.commit.await_count, 2)
        self.assertEqual(stored, [waiting])

    async def test_a_half_dead_pooled_connection_is_retried(self):
        # Seen in an outage test: the pre-ping of a connection that Postgres had
        # dropped mid-reply raised this, and the batch was given up on.
        from asyncpg import InternalClientError
        from src.message.dispatcher import connection_failed

        self.assertTrue(connection_failed(InternalClientError("cannot switch to state 15")))
        self.assertFalse(connection_failed(RuntimeError("a bug")))

    async def retry_until_given_up(self, budget):
        """Dispatch against a database that always refuses; return the tries."""
        from src.event import event_dispatcher as module

        dispatcher = module.EventDispatcher()
        tries = 0

        def refuse():
            nonlocal tries
            tries += 1
            raise ConnectionRefusedError()

        dispatcher.session_factory = refuse
        real_sleep = asyncio.sleep
        with mock.patch.object(module, "DB_RETRY_SECONDS", budget), \
                mock.patch.object(module, "logger") as log, \
                mock.patch.object(
                    module.asyncio, "sleep", side_effect=lambda _: real_sleep(0.005)
                ):
            await asyncio.wait_for(
                dispatcher.dispatch_events({EventType.MESSAGE: [message(1)]}), 5
            )
        log.exception.assert_called_once()
        return tries

    async def test_refused_connections_are_retried_for_the_whole_budget(self):
        # Refusals come back at once, so five tries used to last about a second
        self.assertGreater(await self.retry_until_given_up(0.3), 6)

    async def test_retries_end_with_the_budget(self):
        self.assertEqual(await self.retry_until_given_up(0), 1)

    async def test_delivery_ending_withdraws_readiness_and_closes_sockets(self):
        from src.core import setup
        from src.websocket.manager import WebsocketManager

        manager = WebsocketManager()
        socket = mock.AsyncMock()
        manager.clients["user"] = {socket}
        redis = mock.AsyncMock()
        ended = asyncio.Event()
        bus = mock.Mock(messages=asyncio.Queue())
        bus.run = ended.wait
        closed = asyncio.Event()
        socket.close.side_effect = lambda **kw: closed.set()
        with mock.patch.multiple(
            setup,
            RedisManager=mock.Mock(return_value=redis),
            websocket_manager=manager,
            FanoutBus=mock.Mock(return_value=bus),
            engine=mock.MagicMock(),
            configure_fd_limits=mock.Mock(),
            event_queue=mock.AsyncMock(),
            event_dispatcher=mock.Mock(),
            logger=mock.Mock(),
            signal=mock.Mock(),
        ):
            async with setup.lifespan(None):
                self.assertEqual(await setup.health_check(), {"status": "ok"})
                ended.set()
                await asyncio.wait_for(closed.wait(), 1)
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                # Docker restarts a container that exits, not an unhealthy one
                setup.signal.raise_signal.assert_called_once_with(setup.signal.SIGTERM)
                setup.logger.error.assert_called_once()
                with self.assertRaises(setup.HTTPException) as error:
                    await setup.health_check()
                self.assertEqual(error.exception.status_code, 503)
                new = mock.AsyncMock()
                self.assertFalse(await manager.add_client(None, new))
                new.accept.assert_not_awaited()
                new.close.assert_awaited_once()

    async def test_the_delivery_loop_ending_counts_too(self):
        from src.core import setup
        from src.websocket.manager import WebsocketManager

        bus, loop = asyncio.create_task(asyncio.sleep(60)), asyncio.create_task(asyncio.sleep(0))
        manager = WebsocketManager()
        with mock.patch.multiple(
            setup, websocket_manager=manager, logger=mock.Mock(), signal=mock.Mock()
        ):
            await asyncio.wait_for(setup.watch_delivery(bus, loop), 1)
            setup.signal.raise_signal.assert_called_once()
            await setup.stop_tasks(bus)
        self.assertFalse(manager.delivery_available)

    async def test_failed_probe_cleans_up_before_disconnect(self):
        from src.core import setup

        redis = mock.AsyncMock()
        engine = mock.MagicMock()
        engine.connect.return_value.__aenter__.side_effect = ConnectionError()
        queue = EventQueue()
        stopped = []

        async def disconnect():
            stopped.append(queue._batch_task is None)

        redis.disconnect.side_effect = disconnect
        with mock.patch.multiple(
            setup,
            engine=engine,
            RedisManager=mock.Mock(return_value=redis),
            event_queue=queue,
            event_dispatcher=mock.Mock(),
            websocket_manager=mock.Mock(),
            configure_fd_limits=mock.Mock(),
            stop_tasks=mock.AsyncMock(wraps=setup.stop_tasks),
        ):
            with self.assertRaises(ConnectionError):
                async with setup.lifespan(None):
                    self.fail("Probe must fail before accepting sockets")
            tasks = setup.stop_tasks.await_args.args
            self.assertEqual(len(tasks), 4)
            self.assertTrue(all(task.done() for task in tasks))
            self.assertEqual(stopped, [True])


if __name__ == "__main__":
    unittest.main()
