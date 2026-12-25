"""A Redis that lives in memory, below redis-py's own connection class.

Only the socket is fake: the parser, retry, reconnect and PubSub code under test
are the installed package's. Speaks enough RESP2 for pub/sub.
"""

import asyncio

from redis.asyncio import ConnectionPool, Redis
from redis.asyncio.connection import AbstractConnection
from redis.exceptions import ConnectionError


def _bulk(value) -> bytes:
    if isinstance(value, int):
        return b":%d\r\n" % value
    value = value if isinstance(value, bytes) else str(value).encode()
    return b"$%d\r\n%s\r\n" % (len(value), value)


def _array(*items) -> bytes:
    return b"*%d\r\n" % len(items) + b"".join(map(_bulk, items))


class _Writer:
    def __init__(self, link):
        self.link = link

    def writelines(self, chunks):
        self.link.receive(b"".join(chunks))

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        self.link.drop()

    async def wait_closed(self):
        pass


class Link:
    """One client's connection, as the server sees it."""

    def __init__(self, server):
        self.server = server
        self.reader = asyncio.StreamReader()
        self.open = True
        self.channels: set[bytes] = set()
        self.shards: set[bytes] = set()

    def drop(self):
        if self.open:
            self.open = False
            self.reader.feed_eof()

    def send(self, data: bytes):
        if self.open and not self.server.silent:
            self.reader.feed_data(data)

    def receive(self, data: bytes):
        while data:
            count, _, data = data.partition(b"\r\n")
            args = []
            for _ in range(int(count[1:])):
                size, _, data = data.partition(b"\r\n")
                size = int(size[1:])
                args.append(data[:size])
                data = data[size + 2 :]
            self.command(*args)

    def command(self, name, *args):
        name = name.upper()
        self.server.log.append((name.decode(), *(a.decode() for a in args)))
        held = self.shards if name in (b"SSUBSCRIBE", b"SUNSUBSCRIBE") else self.channels
        if name in (b"SUBSCRIBE", b"SSUBSCRIBE"):
            for topic in args:
                held.add(topic)
                self.send(_array(name.lower(), topic, len(held)))
        elif name in (b"UNSUBSCRIBE", b"SUNSUBSCRIBE"):
            for topic in args:
                held.discard(topic)
                self.send(_array(name.lower(), topic, len(held)))
        elif name == b"PING":
            self.send(_array(b"pong", args[0] if args else b"") if self.channels else b"+PONG\r\n")
        else:
            self.send(b"+OK\r\n")


class FakeRedis:
    def __init__(self):
        self.links: list[Link] = []
        self.log: list[tuple] = []
        self.up = True
        self.silent = False  # accepts bytes, never answers: a half-open peer

    @property
    def live(self) -> list[Link]:
        return [link for link in self.links if link.open]

    def drop_all(self):
        for link in self.links:
            link.drop()

    def publish(self, topic: str, data: str, sharded=False) -> int:
        topic = topic.encode()
        kind = b"smessage" if sharded else b"message"
        to = [x for x in self.live if topic in (x.shards if sharded else x.channels)]
        for link in to:
            link.send(_array(kind, topic, data))
        return len(to)

    def client(self, **kwargs) -> Redis:
        server = self

        class Connection(AbstractConnection):
            async def _connect(self):
                if not server.up:
                    raise ConnectionError("refused")
                link = Link(server)
                server.links.append(link)
                self._reader, self._writer = link.reader, _Writer(link)

            def _host_error(self):
                return "fake"

            def repr_pieces(self):
                return []

        return Redis(connection_pool=ConnectionPool(connection_class=Connection, **kwargs))


async def until(condition, timeout=2):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.001)
