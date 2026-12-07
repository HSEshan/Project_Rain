"""Running out of file descriptors without taking everyone down with it.

At 976 sockets against the container's old limit of 1024 the gateway hit
`EMFILE` and latency collapsed for every connected user, not only the refused
ones (`backend/tests/load/README.md`, Phase 23). Raising `nofile` in compose
moved the cliff; it did not remove it. Two things here keep the process
usable when it gets close:

- **A ceiling on open websockets** below the descriptor limit
  (`resolve_socket_cap`). Past it a new socket is closed with 1013, which the
  client answers by waiting 15 to 30 seconds, while descriptors are still left
  for Redis, Postgres, gRPC and the refusals themselves. Sockets are the only
  thing that grows with load, so this is what keeps `accept()` from failing.
  **In prod this is the only real defence.** Prod runs uvloop, and libuv
  handles `EMFILE` on accept itself (its "emfile trick": free a spare fd,
  accept and drop the pending connections). It never reports the error to
  Python, so connections are dropped silently, with no log line.
- **A loop exception handler for `EMFILE`/`ENFILE`** (`install_fd_exhaustion_handler`)
  in case it fails anyway (something else leaking descriptors, a limit lower
  than expected). **This only covers the stdlib asyncio loop** (Windows dev,
  tests, `--loop asyncio`): its accept path backs off a second on these errors
  but reports each one with a full traceback, a log flood on top of the
  outage. Here they are logged at most once per `FD_LOG_INTERVAL_SECONDS` with
  a count of the ones suppressed. Under uvloop an accept `EMFILE` never
  reaches this handler; only `EMFILE` raised elsewhere (an unretrieved task
  exception, say) can.
"""

import asyncio
import errno
import time
from collections.abc import Callable

import structlog

logger = structlog.get_logger()

FD_EXHAUSTION_ERRNOS = frozenset({errno.EMFILE, errno.ENFILE})

# At most one log line per this many seconds for a repeating capacity event
FD_LOG_INTERVAL_SECONDS = 10.0

# Descriptors kept back from the socket cap: the Redis and Postgres pools, the
# gRPC server and its clients, log files, and sockets that are being refused
# or are still in their HTTP handshake (neither is counted against the cap;
# after `close(1013)` uvicorn can hold one for seconds waiting for the client's
# close frame, so a reconnect storm at the ceiling lands here). A tenth of the
# limit, and never fewer than this. The floor only matters below a limit of
# 2560: at Docker's default soft limit of 1024 it leaves 768 sockets and 256
# spare; prod's 65536 is unaffected (58983).
MIN_FD_RESERVE = 256


def fd_soft_limit() -> int | None:
    """This process's `RLIMIT_NOFILE` soft limit, or None where there is none
    (Windows has no `resource` module) or it is unlimited."""
    try:
        import resource
    except ImportError:
        return None
    soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY or soft <= 0:
        return None
    return soft


def fd_reserve(fd_limit: int) -> int:
    return max(MIN_FD_RESERVE, fd_limit // 10)


def resolve_socket_cap(configured: int, fd_limit: int | None) -> int | None:
    """The most websockets this gateway holds at once; None for no ceiling.

    `configured` is `MAX_OPEN_SOCKETS`: a positive number is used as given,
    a negative one turns the ceiling off, and 0 (the default) derives it from
    the descriptor limit, minus `fd_reserve`. With the limit unknown, 0 means
    no ceiling. 65536 (prod) gives 58983; 1024 would give 768, below the 976
    where the 2026-11-28 load test fell over.
    """
    if configured > 0:
        return configured
    if configured < 0 or fd_limit is None:
        return None
    return max(1, fd_limit - fd_reserve(fd_limit))


class RateLimitedLog:
    """Lets a repeating event through at most once per `interval` seconds.

    `ready()` returns how many were held back since the last one let through,
    or None when this one should stay quiet.
    """

    def __init__(
        self, interval: float, clock: Callable[[], float] = time.monotonic
    ):
        self.interval = interval
        self.clock = clock
        self._last: float | None = None
        self._suppressed = 0

    def ready(self) -> int | None:
        now = self.clock()
        if self._last is not None and now - self._last < self.interval:
            self._suppressed += 1
            return None
        suppressed, self._suppressed = self._suppressed, 0
        self._last = now
        return suppressed


def is_fd_exhaustion(exc: BaseException | None) -> bool:
    return isinstance(exc, OSError) and exc.errno in FD_EXHAUSTION_ERRNOS


def install_fd_exhaustion_handler(
    loop: asyncio.AbstractEventLoop,
    open_sockets: Callable[[], int] = lambda: 0,
    interval: float = FD_LOG_INTERVAL_SECONDS,
):
    """Route `EMFILE`/`ENFILE` reported to `loop` through a rate-limited log.

    Everything else goes to the handler that was installed before, or the
    loop's default. The loop's own recovery is left alone: the stdlib loop
    stops reading the listening socket for a second after one of these, and
    does that whatever the handler does. Returns the handler, for tests.

    Stdlib asyncio loop only, for the accept path. Under uvloop (prod) libuv
    drops connections on an accept `EMFILE` without telling Python, so this
    never fires for it; the socket ceiling is what prevents that case.
    """
    previous = loop.get_exception_handler()
    limiter = RateLimitedLog(interval)

    def handler(loop: asyncio.AbstractEventLoop, context: dict) -> None:
        exc = context.get("exception")
        if not is_fd_exhaustion(exc):
            if previous is not None:
                previous(loop, context)
            else:
                loop.default_exception_handler(context)
            return
        suppressed = limiter.ready()
        if suppressed is None:
            return
        logger.error(
            "Out of file descriptors",
            message=context.get("message"),
            error=errno.errorcode.get(exc.errno, exc.errno),
            fd_limit=fd_soft_limit(),
            sockets=open_sockets(),
            suppressed=suppressed,
        )

    loop.set_exception_handler(handler)
    return handler
