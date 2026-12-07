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
- **A loop exception handler for `EMFILE`/`ENFILE`** (`install_fd_exhaustion_handler`)
  in case it fails anyway (something else leaking descriptors, a limit lower
  than expected). asyncio's accept path already backs off a second on these
  errors, but reports each one with a full traceback; under load that is a log
  flood on top of the outage. Here they are logged at most once per
  `FD_LOG_INTERVAL_SECONDS` with a count of the ones suppressed.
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
# gRPC server and its clients, log files, and sockets that are being refused.
# A tenth of the limit, and never fewer than this.
MIN_FD_RESERVE = 128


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
    no ceiling. 65536 (prod) gives 58983; 1024 would give 896, below the 976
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
    loop's default. The loop's own recovery is left alone: asyncio stops
    reading the listening socket for a second after one of these, and does
    that whatever the handler does. Returns the handler, for tests.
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
