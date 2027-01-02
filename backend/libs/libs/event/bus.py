"""Live events over Redis pub/sub: a topic per user and per channel.

Lossy by nature. Redis hands an event to whoever is subscribed at that moment and
forgets it, so what matters here is that a loss is never silent. A gateway that
lost its connection says so (`on_restored`), and its clients catch up from
Postgres: `READY`, then `resume` with the change numbers they hold.

Plain SUBSCRIBE, not the sharded form: the async redis-py 6 client has no
`ssubscribe`, and on one Redis it would gain nothing.
"""

import asyncio
from collections import Counter
from collections.abc import Callable, Iterable

import structlog
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from .schema import Event, TargetType

logger = structlog.get_logger()

# Topics per SUBSCRIBE command
TOPICS_PER_COMMAND = 500


def user_topic(user_id: str) -> str:
    return f"u:{user_id}"


def channel_topic(channel_id: str) -> str:
    return f"ch:{channel_id}"


def topic_of(event: Event) -> str:
    named = user_topic if event.target_type is TargetType.USER else channel_topic
    return named(event.target_id)


class BusPublisher:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def publish_many(self, events: Iterable[Event]) -> None:
        """In order, as one pipeline."""
        pipe = self.redis.pipeline(transaction=False)
        for event in events:
            pipe.publish(topic_of(event), event.model_dump_json())
        if len(pipe):
            await pipe.execute()


def bus_client(host: str, port: int, db: int) -> Redis:
    """A connection for `FanoutBus`, which has to hear about a lost one.

    Left alone, redis-py reconnects and subscribes again without telling anyone,
    and what was published in between is gone. No retries means it raises.
    """
    return Redis(
        host=host,
        port=port,
        db=db,
        retry=Retry(NoBackoff(), 0),
        socket_connect_timeout=2,
        socket_timeout=5,
    )


class FanoutBus:
    """One supervised subscriber.

    `add` and `discard` only record what is wanted, at once and without waiting,
    so they can sit right beside the change they belong to. One writer sends the
    difference, so a quick leave and join cannot reach Redis the wrong way round.
    """

    def __init__(
        self,
        client: Redis,
        on_restored: Callable[[], None],
        *,
        ping_every: float = 10,
        retry_after: float = 1,
        queue_size: int = 10_000,
    ):
        self.client = client
        self.on_restored = on_restored
        self.ping_every = ping_every
        self.retry_after = retry_after
        # Read by someone else, never by the reader itself: handling an event may
        # wait for a subscription, whose answer only the reader can read.
        self.messages: asyncio.Queue[bytes] = asyncio.Queue(queue_size)
        # Goes up with every lost connection. Whoever caught up in an earlier one
        # has to again.
        self.epoch = 0
        self._wanted: dict[str, asyncio.Event] = {}  # set once Redis confirmed it
        self._dirty: set[str] = set()
        self._changed = asyncio.Event()
        self._start_over()

    def _start_over(self) -> None:
        """Nothing is subscribed. Done the moment a connection is lost, not when
        the next one opens: `add` must not trust the dead one in between."""
        self._sent: set[str] = set()
        self._unanswered: Counter[str] = Counter()
        self._restoring = set(self._wanted)
        self._dirty = set(self._wanted)
        self._changed.set()

    def add(self, *topics: str) -> None:
        for topic in topics:
            if topic in self._wanted:
                continue
            self._wanted[topic] = confirmed = asyncio.Event()
            if topic in self._sent and not self._unanswered[topic]:
                confirmed.set()  # taken back before the writer dropped it
            self._mark(topic)

    def discard(self, *topics: str) -> None:
        for topic in topics:
            confirmed = self._wanted.pop(topic, None)
            if confirmed is None:
                continue
            confirmed.set()  # nobody should go on waiting for it
            self._restoring.discard(topic)
            self._mark(topic)

    def _mark(self, topic: str) -> None:
        self._dirty.add(topic)
        self._changed.set()

    async def ready(self, *topics: str) -> None:
        """Until Redis has confirmed all of them, through a lost connection too.

        All at the same moment: one confirmed before a loss is not confirmed now.
        """
        while waiting := next(
            (
                confirmed
                for topic in topics
                if (confirmed := self._wanted.get(topic)) and not confirmed.is_set()
            ),
            None,
        ):
            await waiting.wait()

    async def run(self) -> None:
        """Until cancelled."""
        lost = False
        while True:
            try:
                await self._serve(announce=lost)
            except Exception as error:
                logger.warning(
                    "Event bus lost, reconnecting",
                    error=repr(getattr(error, "exceptions", error)),
                    topics=len(self._wanted),
                )
            lost = True
            await asyncio.sleep(self.retry_after)

    async def _serve(self, announce: bool) -> None:
        pubsub = self.client.pubsub()
        try:
            await pubsub.connect()
            async with asyncio.TaskGroup() as group:
                group.create_task(self._write(pubsub))
                group.create_task(self._read(pubsub, announce))
        finally:
            # Closing the transport may itself block. Invalidate first.
            self.epoch += 1
            for topic in self._wanted:
                self._wanted[topic].clear()
            self._start_over()
            await pubsub.aclose()

    async def _write(self, pubsub: PubSub) -> None:
        while True:
            await self._changed.wait()
            self._changed.clear()
            dirty, self._dirty = self._dirty, set()
            gone = [t for t in dirty if t in self._sent and t not in self._wanted]
            new = [t for t in dirty if t in self._wanted and t not in self._sent]
            self._sent.difference_update(gone)
            self._sent.update(new)
            self._unanswered.update(new)
            for command, topics in ((pubsub.unsubscribe, gone), (pubsub.subscribe, new)):
                for start in range(0, len(topics), TOPICS_PER_COMMAND):
                    await command(*topics[start : start + TOPICS_PER_COMMAND])

    async def _read(self, pubsub: PubSub, announce: bool) -> None:
        pinged = False
        while True:
            if announce and not self._restoring:
                announce = False
                logger.info("Event bus restored", topics=len(self._wanted))
                self.on_restored()
            message = await pubsub.get_message(timeout=self.ping_every)
            if message is None:
                # A peer that vanished without closing looks like a quiet one
                if pinged:
                    raise ConnectionError("No answer to PING")
                await pubsub.ping()
                pinged = True
                continue
            pinged = False
            if message["type"] == "subscribe":
                self._confirmed(message["channel"].decode())
            elif message["type"] == "message":
                # Raises when full. Falling this far behind is a loss like any
                # other, and is repaired the same way.
                self.messages.put_nowait(message["data"])

    def _confirmed(self, topic: str) -> None:
        self._unanswered[topic] -= 1
        if self._unanswered[topic] > 0:
            return  # the answer to an older request, dropped since
        del self._unanswered[topic]
        self._restoring.discard(topic)
        if topic in self._sent and topic in self._wanted:
            self._wanted[topic].set()
