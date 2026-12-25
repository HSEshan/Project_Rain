import asyncio
import itertools
import random
from collections import deque
from datetime import datetime, timezone
from weakref import WeakValueDictionary

import structlog
from fastapi import WebSocket, status
from libs.event.bus import FanoutBus, channel_topic, user_topic
from libs.rate_limit import RateLimit, hit
from libs.sessions import is_revoked, revoked_among
from src.auth.models import CurrentUser
from src.core.capacity import FD_LOG_INTERVAL_SECONDS, RateLimitedLog
from src.core.config import settings
from src.redis.redis_manager import ROUTE_PIPELINE_CHUNK, RedisManager
from src.websocket.mapping import UserMapping

logger = structlog.get_logger()

# Lifetime of `user:{id}:grpc_endpoint`. Three reassert intervals (30 s each,
# `core/setup.py`), so one missed reassert does not unroute anyone, and a
# gateway that dies leaves the key behind for at most this long.
#
# Deliberately *not* the access token's expiry. It used to be, and the socket
# outlives the token: after the hour the route lapsed, reassert stopped writing
# it, and every user-addressed event was dropped while the socket stayed open,
# `channels_changed` included. So a kicked user's gateway never learned to stop
# fanning the guild's messages out to them. The token's expiry now bounds the
# socket instead (`api/router.py` closes it with 1008 at `exp`), and the route
# lives exactly as long as some socket for the user does.
USER_ROUTE_TTL_SECONDS = 90

# Sockets one user may hold on this gateway at once. Tabs and the overlap of a
# reconnect need a handful; without a ceiling one signed-in script could open
# sockets without limit, and every event for that user fans out to each one.
MAX_SOCKETS_PER_USER = 10
# Users per Postgres query in the membership recheck.
RECHECK_QUERY_CHUNK = 500

# Connects one user may make per minute, across every gateway (the counter is
# in Redis). The socket cap bounds what a user holds at once; this bounds the
# churn of opening and dropping sockets, each of which walks the user's channels
# in Redis and Postgres. A person reloading, or the client's own reconnect
# backoff, stays far below it. Counted before the cap, so refused attempts count.
CONNECT_RATE = RateLimit("ws:connect", 30, 60)

# "Try again later". Not 1008: the client answers 1008 by renewing its token
# and reconnecting at once, while any other code gets its backoff.
WS_1013_TRY_AGAIN_LATER = 1013
# "Service restart": the client comes straight back, and catches up on the way
WS_1012_SERVICE_RESTART = 1012
# How long a connect waits for Redis to confirm its topics
SUBSCRIBE_TIMEOUT_SECONDS = 5
# Everyone whose socket missed events reconnects, but not in the same instant
CATCH_UP_SPREAD_SECONDS = 5


# Includes time waiting behind earlier frames. The consumer allows 5 s.
FRAME_TIMEOUT_SECONDS = 2
MAX_PENDING_FRAMES = 256
_closing: set[asyncio.Task] = set()


# Close reason for a socket whose session was signed out or revoked
SESSION_ENDED = "Session ended"


class SocketWriter:
    """One FIFO per connection. Only a nonempty FIFO needs a task.

    A held writer queues without sending until `release`, which puts one frame
    in front of everything queued so far.
    """

    def __init__(self, socket: WebSocket, held: bool = False):
        self.socket = socket
        self.held = held
        self.pending: deque[tuple[float, str | dict]] = deque()
        self.task: asyncio.Task | None = None
        self.stopped = False
        self.session_ended = False

    def enqueue(self, frame: str | dict) -> bool:
        if self.stopped:
            return False
        if len(self.pending) >= MAX_PENDING_FRAMES:
            self._retire()
            return False
        deadline = asyncio.get_running_loop().time() + FRAME_TIMEOUT_SECONDS
        self.pending.append((deadline, frame))
        self._start()
        return True

    def release(self, first: str | dict) -> None:
        if self.stopped or not self.held:
            return
        self.held = False
        # The wait was ours, not a slow client's: every deadline starts now.
        deadline = asyncio.get_running_loop().time() + FRAME_TIMEOUT_SECONDS
        frames = [first, *(frame for _, frame in self.pending)]
        self.pending = deque((deadline, frame) for frame in frames)
        self._start()

    def _start(self):
        if self.task is None and not self.held:
            self.task = asyncio.create_task(self._drain())

    async def _drain(self):
        try:
            while self.pending:
                deadline, frame = self.pending[0]
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    if isinstance(frame, str):
                        await self.socket.send_text(frame)
                    else:
                        await self.socket.send_json(frame)
                self.pending.popleft()
        except Exception:
            if not self.stopped:
                self._retire()
        finally:
            self.task = None

    def stop(self):
        self.stopped = True
        self.pending.clear()
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()

    def _retire(self):
        logger.warning(f"{len(self.pending)} / {len(self.pending)} sends failed")
        self.close(WS_1013_TRY_AGAIN_LATER)

    def close(self, code: int, reason: str | None = None):
        """Drop what is queued and close, without waiting for the client."""
        if self.stopped:
            return
        self.stop()
        # Even the close handshake can block on a full transport.
        task = asyncio.create_task(self._close(code, reason))
        _closing.add(task)
        task.add_done_callback(_closing.discard)

    async def _close(self, code: int, reason: str | None):
        try:
            async with asyncio.timeout(FRAME_TIMEOUT_SECONDS):
                await self.socket.close(code=code, reason=reason)
        except Exception:
            logger.debug("Socket close failed")


class WebsocketManager:
    """Sockets held by this gateway instance.

    A user may hold several at once — a second browser tab, or the overlap
    while a reconnect replaces a dying socket. Every one of them gets the
    user's events, and the user's routing (`user:{id}:grpc_endpoint`, the
    channel endpoint sets) is only torn down when the last one goes away.
    """

    def __init__(self):
        self._writers: dict[WebSocket, SocketWriter] = {}
        # The session each socket was opened by, to close them when it ends
        self._sessions: dict[WebSocket, str] = {}
        self.clients: dict[str, set[WebSocket]] = {}
        # One lock per user, held across every routing change for that user.
        # Connect, disconnect and refresh each walk the user's channels with an
        # await per Redis call, and a reload is exactly a disconnect and a
        # connect at the same moment: interleaved, the teardown removed routes
        # the new socket had just added and then deleted its user endpoint,
        # leaving a connected client that silently received nothing.
        # Both async with and the reassert pass keep a strong reference
        # while waiting and holding. Only idle locks can disappear.
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.delivery_available = True
        # One reassert pass at a time. A pass holds several users' locks at
        # once (see `reassert_routes`); two passes taking them in different
        # orders could deadlock each other.
        self._reassert_lock = asyncio.Lock()
        # When each connected user's routing was last rebuilt (a connect or an
        # event refresh), from one counter. The membership recheck reads
        # Postgres with no lock held and skips anyone stamped since, so it
        # never applies a read older than what the user already has.
        self._stamps: dict[str, int] = {}
        self._stamp_counter = itertools.count(1)
        self.grpc_endpoint: str | None = None
        self.redis_manager: RedisManager | None = None
        self.bus: FanoutBus | None = None
        # The bus connection (`FanoutBus.epoch`) each socket has been complete
        # since. After a loss, whoever is on an older one missed events.
        self._epochs: dict[WebSocket, int] = {}
        self._catching_up: asyncio.Task | None = None
        self.user_mapping: UserMapping = UserMapping()
        self.max_sockets_per_user: int = MAX_SOCKETS_PER_USER
        # Ceiling on every socket this gateway holds, whoever's; None is no
        # ceiling. Set at startup from `MAX_OPEN_SOCKETS` and the open-file
        # limit (`core/capacity.py`), so the process refuses sockets with 1013
        # before it runs out of descriptors and `accept()` starts failing.
        self.max_open_sockets: int | None = None
        # Sockets that got past that ceiling and have not been removed yet.
        # Taken without an await between the check and the add, so concurrent
        # handshakes cannot all squeeze past the last free place; `clients`
        # is only filled later, after the rate limit and the user's lock.
        self._admitted: set[WebSocket] = set()
        self._cap_log = RateLimitedLog(FD_LOG_INTERVAL_SECONDS)

    @property
    def open_sockets(self) -> int:
        return len(self._admitted)

    def _lock(self, user_id: str) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    def set_grpc_endpoint(self, grpc_endpoint: str):
        """
        Set the gRPC endpoint for the service.
        """
        self.grpc_endpoint = grpc_endpoint
        logger.info(f"gRPC endpoint set to {grpc_endpoint}")

    def set_redis_manager(self, redis_manager: RedisManager):
        """
        Set the Redis manager for the service.
        """
        self.redis_manager = redis_manager
        logger.info("Redis manager set")

    def set_bus(self, bus: FanoutBus):
        self.bus = bus

    def _join_topics(self, topics: list[str]) -> None:
        """Call beside the mapping change, with no await in between: the topics
        then always match who is here, whatever runs at the same time."""
        if self.bus:
            self.bus.add(*topics)

    def _leave_topics(self, topics: list[str]) -> None:
        if self.bus:
            self.bus.discard(*topics)

    async def _topics_ready(self, topics: list[str]) -> None:
        if self.bus:
            async with asyncio.timeout(SUBSCRIBE_TIMEOUT_SECONDS):
                await self.bus.ready(*topics)

    def catch_up(self) -> None:
        """The bus is back, and what was sent meanwhile reached nobody here.
        Reconnecting is the repair clients already have: `READY`, then `resume`.
        """
        if self._catching_up:
            self._catching_up.cancel()
        self._catching_up = asyncio.create_task(self._close_behind())

    async def _close_behind(self) -> None:
        behind = [s for s, epoch in self._epochs.items() if epoch != self.bus.epoch]
        logger.warning("Events were missed, reconnecting clients", sockets=len(behind))
        random.shuffle(behind)
        for socket in behind:
            if writer := self._writers.get(socket):
                writer.close(WS_1012_SERVICE_RESTART, "Catching up")
            await asyncio.sleep(min(CATCH_UP_SPREAD_SECONDS / len(behind), 0.05))

    async def add_client(
        self, current_user: CurrentUser, websocket: WebSocket, hold: bool = False
    ) -> bool:
        """
        Add a client to the service - set the user's gRPC endpoint, then add this endpoint to the user's channels

        Returns False, having closed the socket, with 1008 when its session has
        ended, or with 1013 when the gateway already holds `max_open_sockets`, the user has
        connected more than `CONNECT_RATE` allows, or already holds
        `max_sockets_per_user` sockets here. The socket is registered
        before any Redis call, so if one of those raises the caller's
        `remove_client` still finds it and unregisters it.

        With `hold`, events for this socket queue until `send_first`.
        """
        if not self.delivery_available:
            await websocket.close(code=WS_1013_TRY_AGAIN_LATER)
            return False
        await websocket.accept()

        # Before the rate limit: a full gateway should not spend a Redis call
        # per refusal, and a refusal here is not the user's fault.
        if not self._admit(websocket):
            await websocket.close(
                code=WS_1013_TRY_AGAIN_LATER, reason="Gateway full"
            )
            return False

        # Before the rate limit: a stolen token must not use up its owner's
        # connects. The caller checks again once the socket is registered.
        if await is_revoked(
            getattr(self.redis_manager, "redis", None), current_user.session_id
        ):
            self._admitted.discard(websocket)
            logger.info("Session ended, refusing socket", user=current_user.id)
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION, reason=SESSION_ENDED
            )
            return False

        if not await self._connect_allowed(current_user.limit_key):
            self._admitted.discard(websocket)
            await websocket.close(
                code=WS_1013_TRY_AGAIN_LATER, reason="Too many connection attempts"
            )
            return False

        async with self._lock(current_user.id):
            # Delivery may have stopped during admission or lock acquisition.
            if not self.delivery_available:
                self._admitted.discard(websocket)
                await websocket.close(code=WS_1013_TRY_AGAIN_LATER)
                return False
            held = self._held_by(current_user)
            if held >= self.max_sockets_per_user:
                logger.warning(
                    "Socket cap reached, refusing connection",
                    user=current_user.id,
                    sockets=held,
                )
                self._admitted.discard(websocket)
                await websocket.close(
                    code=WS_1013_TRY_AGAIN_LATER, reason="Too many connections"
                )
                return False
            await self._register(current_user, websocket, hold)
        return True

    def _held_by(self, user: CurrentUser) -> int:
        """Sockets that count against `max_sockets_per_user`: all of the user's,
        or this session's for the demo account, which every visitor shares."""
        sockets = self.clients.get(user.id, ())
        if not user.is_demo:
            return len(sockets)
        return sum(self._sessions.get(s) == user.session_id for s in sockets)

    def _admit(self, websocket: WebSocket) -> bool:
        """Take a place under `max_open_sockets`; False when there is none.

        No await in here: the check and the add have to happen in one step.
        Refusals are logged at most once per `FD_LOG_INTERVAL_SECONDS`, since
        at the ceiling they arrive as fast as clients can connect.
        """
        cap = self.max_open_sockets
        if cap is not None and len(self._admitted) >= cap:
            suppressed = self._cap_log.ready()
            if suppressed is not None:
                logger.warning(
                    "Gateway socket ceiling reached, refusing connections",
                    sockets=len(self._admitted),
                    ceiling=cap,
                    suppressed=suppressed,
                )
            return False
        self._admitted.add(websocket)
        return True

    async def _connect_allowed(self, limit_key: str) -> bool:
        """Count this connect against `CONNECT_RATE`. Fails open: no Redis, or a
        Redis error (`libs.rate_limit.hit`), lets the connect through."""
        if not settings.RATE_LIMIT_ENABLED:
            return True
        redis = getattr(self.redis_manager, "redis", None)
        decision = await hit(redis, CONNECT_RATE, limit_key)
        # Once per window, on the first refusal. Every refused attempt used to
        # log, and a looping client made that ~100 lines a minute per tab. The
        # window's later refusals still close 1013; they just stay quiet.
        if not decision.allowed and decision.count == CONNECT_RATE.limit + 1:
            logger.warning(
                "Connect rate limit reached, refusing connection",
                user=limit_key,
                retry_after=decision.retry_after,
            )
        return decision.allowed

    async def _register(
        self, current_user: CurrentUser, websocket: WebSocket, hold: bool = False
    ):
        sockets = self.clients.setdefault(current_user.id, set())
        sockets.add(websocket)
        self._writers[websocket] = SocketWriter(websocket, held=hold)
        self._sessions[websocket] = current_user.session_id
        self._stamp(current_user.id)

        await self.redis_manager.set_user_grpc_endpoint(
            current_user.id, self.grpc_endpoint, USER_ROUTE_TTL_SECONDS
        )

        channel_ids = await self.redis_manager.get_user_channel_ids(current_user.id)

        # Mapped before the write, so if the pipeline fails part way the
        # caller's `remove_client` still SREMs every channel it may have added.
        for channel_id in channel_ids:
            self.user_mapping.add_mapping(current_user.id, channel_id)
        topics = [user_topic(current_user.id), *map(channel_topic, channel_ids)]
        self._join_topics(topics)
        await self.redis_manager.add_grpc_endpoint_to_channels(
            channel_ids, self.grpc_endpoint
        )
        # The caller reads the snapshot next. Whatever is sent after that read
        # has to find this gateway subscribed, or it is lost without a trace.
        await self._topics_ready(topics)
        if self.bus:
            self._epochs[websocket] = self.bus.epoch

        # The id only: the whole user carried the email into log retention
        logger.info(
            "Client connected",
            user=current_user.id,
            sockets=len(sockets),
            channels=len(channel_ids),
        )

    async def refresh_user_channels(self, user_id: str):
        """
        Re-read a connected user's channel membership.

        REST mutations (guild invite accepted, channel created) change
        membership behind this gateway's back. The cached set is dropped so the
        next read hits Postgres, and any new channel is registered against this
        instance's gRPC endpoint — otherwise the user would receive nothing from
        that channel until they reconnect.
        """
        async with self._lock(user_id):
            await self._refresh(user_id)

    async def refresh_users(self, user_ids: list[str]) -> None:
        """`refresh_user_channels` for many, with one Postgres query. A change in
        a big guild names every member, and events wait behind this."""
        user_ids = [user_id for user_id in user_ids if user_id in self.clients]
        if len(user_ids) < 2:
            for user_id in user_ids:
                await self.refresh_user_channels(user_id)
            return
        await self.redis_manager.delete_channels_of_users(user_ids)
        stamps = {}
        for user_id in user_ids:
            self._stamp(user_id)
            stamps[user_id] = self._stamps[user_id]
        channels = await self.redis_manager.query_channels_for_users(user_ids)
        for user_id in user_ids:
            try:
                async with self._lock(user_id):
                    # Again: a connect in progress may have saved an older list
                    await self.redis_manager.delete_channels_of_users([user_id])
                    if self._stamps.get(user_id) != stamps[user_id]:
                        # Connected or refreshed since, maybe from an older read
                        await self._refresh(user_id)
                    elif user_id in self.clients:
                        await self._apply_channels(user_id, channels.get(user_id, []))
            except Exception:
                # The others still need theirs, and the recheck covers this one
                logger.exception("Channel refresh failed", user=user_id)

    async def recheck_memberships(self) -> int:
        """Re-read every connected user's channels from Postgres; returns how
        many users were brought up to date.

        `refresh_user_channels` normally runs only when a `channels_changed`
        event reaches this gateway, and that event is best effort: rest_api
        drops it during a Redis outage, and the consumer acks old notifications
        unsent after a long outage. A kicked or banned user whose event was lost
        kept receiving the guild's channel events on their open socket until
        their token expired (authz review 2026-12-09, L1). Run periodically by
        `core.setup.recheck_loop`, its own task, this caps that at one interval.

        One Postgres query per `RECHECK_QUERY_CHUNK` users, made with no lock
        held; then each user's mapping is corrected under that user's lock, one
        lock at a time, so it cannot deadlock with a reassert pass. The channel
        cache is not touched, so a recheck cannot put back a membership rest_api
        has just invalidated. A user whose routing changed between the query and
        their lock (an event refresh, a connect, a disconnect) is skipped: what
        was read may already be older than what they have. An error for one
        user is counted and the pass goes on; a Postgres error ends the pass.
        """
        rechecked = failed = 0
        users = list(self.clients)
        for start in range(0, len(users), RECHECK_QUERY_CHUNK):
            chunk = users[start : start + RECHECK_QUERY_CHUNK]
            stamps = {user_id: self._stamps.get(user_id) for user_id in chunk}
            channels = await self.redis_manager.query_channels_for_users(chunk)
            for user_id in chunk:
                async with self._lock(user_id):
                    if user_id not in self.clients:
                        continue
                    if self._stamps.get(user_id) != stamps[user_id]:
                        continue
                    try:
                        await self._apply_channels(
                            user_id, channels.get(user_id, []), periodic=True
                        )
                    except Exception:
                        failed += 1
                        continue
                    rechecked += 1
        if failed:
            logger.warning(
                "Membership recheck failed for some users",
                failed=failed,
                rechecked=rechecked,
            )
        return rechecked

    def _stamp(self, user_id: str) -> None:
        """Mark that this user's routing was just rebuilt from fresher data."""
        self._stamps[user_id] = next(self._stamp_counter)

    async def _refresh(self, user_id: str):
        if user_id not in self.clients:
            return

        self._stamp(user_id)
        await self.redis_manager.delete_user_channels(user_id)
        channel_ids = await self.redis_manager.get_user_channel_ids(user_id)
        await self._apply_channels(user_id, channel_ids)

    async def _apply_channels(
        self, user_id: str, channel_ids: list[str], periodic: bool = False
    ):
        """Make this user's mapping and channel routes match `channel_ids`."""
        known_channel_ids = set(self.user_mapping.get_user_channel_ids(user_id))

        added_channel_ids = [c for c in channel_ids if c not in known_channel_ids]
        for channel_id in added_channel_ids:
            self.user_mapping.add_mapping(user_id, channel_id)
        added_topics = [channel_topic(c) for c in added_channel_ids]
        self._join_topics(added_topics)
        await self.redis_manager.add_grpc_endpoint_to_channels(
            added_channel_ids, self.grpc_endpoint
        )

        removed_channel_ids = known_channel_ids - set(channel_ids)
        emptied_channel_ids = [
            channel_id
            for channel_id in removed_channel_ids
            if self.user_mapping.remove_mapping(user_id, channel_id)
        ]
        self._leave_topics([channel_topic(c) for c in emptied_channel_ids])
        await self._remove_empty_routes(emptied_channel_ids)
        # Before the client hears of the change and opens the new channel
        await self._topics_ready(added_topics)

        if not periodic:
            logger.info(f"Refreshed channels for {user_id}: {channel_ids}")
        elif added_channel_ids or removed_channel_ids:
            # The periodic recheck found what an event should have told us:
            # a `channels_changed` was lost somewhere. Ids only, no names.
            logger.warning(
                "Membership recheck changed a user's channels",
                user=user_id,
                added=len(added_channel_ids),
                removed=len(removed_channel_ids),
            )

    async def _remove_empty_routes(self, channels: list[str]):
        # A different user can join while SREM is in flight. Repair only
        # channels that changed, checking again in case the new member left
        # during the repair. Each retry requires another membership change.
        # Ordinary SADDs already hold the joining user's lock through the write.
        present = False
        while channels:
            write = (
                self.redis_manager.add_grpc_endpoint_to_channels
                if present
                else self.redis_manager.remove_grpc_endpoint_from_channels
            )
            await write(channels, self.grpc_endpoint)
            channels = [
                channel for channel in channels
                if bool(self.user_mapping.get_channel_user_ids(channel)) != present
            ]
            present = not present

    async def remove_client(self, client_id: str, websocket: WebSocket | None = None):
        """
        Remove one of a client's sockets.

        `websocket` identifies which socket is going away. Only the last one
        tears down the user's routing — otherwise closing one tab would unroute
        the tab that is still open.
        """
        # Its place under the ceiling is given back at once, whatever the Redis
        # teardown below does; the socket itself is already closed.
        if websocket is not None:
            self._admitted.discard(websocket)
        async with self._lock(client_id):
            await self._unregister(client_id, websocket)

    async def _unregister(self, client_id: str, websocket: WebSocket | None):
        sockets = self.clients.get(client_id)
        if not sockets:
            return

        for socket in sockets if websocket is None else (websocket,):
            self._sessions.pop(socket, None)
            self._epochs.pop(socket, None)
            writer = self._writers.pop(socket, None)
            if writer:
                writer.stop()

        if websocket is not None:
            sockets.discard(websocket)
        else:
            # No socket named: the caller is dropping the client entirely
            self._admitted.difference_update(sockets)
            sockets.clear()

        if sockets:
            logger.info(
                f"Socket closed for {client_id}, {len(sockets)} still connected"
            )
            return

        del self.clients[client_id]
        self._stamps.pop(client_id, None)
        empty_channel_ids = self.user_mapping.remove_user_from_channels(client_id)
        self._leave_topics(
            [user_topic(client_id), *map(channel_topic, empty_channel_ids)]
        )
        await self._remove_empty_routes(empty_channel_ids)
        await self.redis_manager.delete_user_grpc_endpoint(client_id)
        logger.info(f"Client {client_id} disconnected")

    async def reassert_routes(self):
        """Write this gateway's routes again, for every user it holds.

        Routes are otherwise written only on connect and on a membership refresh,
        so anything that removed one behind the gateway's back (the consumer
        pruning an endpoint it believed dead, a Redis restart that lost keys)
        would leave a connected user silently unreachable until they reconnect.
        Run periodically by `core.setup.reassert_loop`, its own task, so a slow
        pass cannot starve the heartbeat.

        Each user's routes are written under that user's lock, so a pass cannot
        put back a route that a concurrent teardown is removing. It used to be
        one round trip per channel; now users are gathered, each with its lock
        held, until about ROUTE_PIPELINE_CHUNK commands are queued, and the
        batch goes out in one pipeline before the locks are released. A lock
        that is already taken (a connect, a disconnect, a refresh) flushes the
        batch first, so the locks held are never kept waiting on someone else's
        Postgres query. Only this method holds more than one user lock, and
        `_reassert_lock` keeps it to one pass at a time, so nothing can wait in
        a cycle.

        A Redis error ends the pass and is raised, the locks released; the
        users already written stay written, and the next pass covers the rest.
        """
        async with self._reassert_lock:
            await self._reassert_all()

    async def _reassert_all(self):
        held: list[asyncio.Lock] = []
        routes: list[tuple[str, list[str]]] = []
        queued = 0

        async def flush(keep: asyncio.Lock | None = None):
            """Write the batch, then release every held lock but `keep`."""
            nonlocal queued
            try:
                if routes:
                    await self.redis_manager.write_routes(
                        routes, self.grpc_endpoint, USER_ROUTE_TTL_SECONDS
                    )
            finally:
                routes.clear()
                queued = 0
                for lock in held:
                    if lock is not keep:
                        lock.release()
                held[:] = [keep] if keep in held else []

        try:
            for user_id in list(self.clients):
                lock = self._lock(user_id)
                if held and lock.locked():
                    await flush()
                await lock.acquire()
                held.append(lock)
                if user_id not in self.clients:
                    continue
                channel_ids = list(self.user_mapping.get_user_channel_ids(user_id))
                cost = 1 + len(channel_ids)
                if routes and queued + cost > ROUTE_PIPELINE_CHUNK:
                    # What is queued fits one pipeline; this user starts the
                    # next batch, its lock kept so its channels stay current.
                    await flush(keep=lock)
                routes.append((user_id, channel_ids))
                queued += cost
            await flush()
        finally:
            # Cancelled or failed between flushes: never leave a user locked.
            while held:
                held.pop().release()

    def close_session(self, user_id: str, session_id: str | None) -> None:
        """Close the sockets one session opened, and not the user's others.

        The client answers 1008 by renewing, which is refused, so it signs out.
        """
        if session_id is None:
            return
        for socket in self.clients.get(user_id, ()):
            if self._sessions.get(socket) == session_id:
                self._end(socket)

    async def recheck_sessions(self) -> None:
        """Close the sockets of every session on the revocation list.

        `close_session` runs only if its event arrives, and events are best
        effort. Run periodically by `core.setup.recheck_loop`, this caps how
        long a lost one leaves a signed-out socket open.
        """
        ended = await revoked_among(
            self.redis_manager.redis, set(self._sessions.values())
        )
        for socket, session_id in self._sessions.items():
            if session_id in ended:
                self._end(socket)

    def _end(self, socket: WebSocket) -> None:
        logger.info("Session ended, closing socket")
        writer = self._writers[socket]
        writer.session_ended = True
        writer.close(status.WS_1008_POLICY_VIOLATION, SESSION_ENDED)

    def session_ended(self, socket: WebSocket) -> bool:
        """Whether this socket is being closed because its session is over."""
        writer = self._writers.get(socket)
        return writer is None or writer.session_ended

    def send_first(self, socket: WebSocket, frame: str | dict) -> None:
        """Send `frame`, then whatever queued while the socket was held."""
        writer = self._writers.get(socket)
        if writer is not None:
            writer.release(frame)

    def enqueue_frame(self, socket: WebSocket, frame: str | dict) -> bool:
        writer = self._writers.get(socket)
        return writer is not None and writer.enqueue(frame)

    def get_client_sockets(self, client_id: str) -> list[WebSocket]:
        """
        Every socket this client holds on this instance; empty if none.

        Leaves out one that is being closed for not keeping up. It stays
        registered until its connection ends, which can take a while.
        """
        return [
            socket
            for socket in self.clients.get(client_id, ())
            if not ((writer := self._writers.get(socket)) and writer.stopped)
        ]


def seconds_until(exp: int) -> float:
    """How long until a token's `exp`; negative once it has passed."""
    expiration = datetime.fromtimestamp(exp, tz=timezone.utc)
    return (expiration - datetime.now(timezone.utc)).total_seconds()


websocket_manager = WebsocketManager()
