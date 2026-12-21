"""Reading Postgres while a client waits, without letting it wait for long."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

import structlog

logger = structlog.get_logger()

T = TypeVar("T")

# Shorter than the client waits before it asks rest_api instead
# (`frontend/src/shared/snapshot.ts`, `resume.ts`).
READ_TIMEOUT_SECONDS = 2
# Reads at once. The pool also persists messages, and after a restart every
# client reconnects together. Those that cannot get a turn in time send their
# client to rest_api.
MAX_CONCURRENT_READS = 4
_slots = asyncio.Semaphore(MAX_CONCURRENT_READS)
# Holds each read until it ends: asyncio keeps only weak references to tasks.
_reads: set[asyncio.Task] = set()


async def read_in_time(
    what: str, user_id: str, read: Callable[[], Awaitable[T]]
) -> T | None:
    """What `read` returns, or None on an error or a timeout.

    The read is a task of its own because `asyncio.timeout` would not be a limit
    here: a cancelled query still waits for its connection to close, which takes
    far longer when Postgres has stopped answering. The read keeps its slot
    until then, so stuck connections stay bounded too.
    """
    task = asyncio.create_task(_in_turn(what, user_id, read))
    _reads.add(task)
    task.add_done_callback(_reads.discard)
    try:
        await asyncio.wait({task}, timeout=READ_TIMEOUT_SECONDS)
    finally:
        timed_out = not task.done()
        if timed_out:
            task.cancel()
    if timed_out:
        logger.warning(f"{what} timed out", user=user_id)
        return None
    return task.result()


async def _in_turn(
    what: str, user_id: str, read: Callable[[], Awaitable[T]]
) -> T | None:
    async with _slots:
        try:
            return await read()
        except Exception:
            logger.exception(f"{what} failed", user=user_id)
            return None
