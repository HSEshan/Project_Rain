"""The work nobody is waiting for: sending events, and housekeeping.

    python -m src.worker

The `worker` service runs this from rest_api's own image, because the jobs are
rest_api's code. It answers no requests.
"""

import asyncio
import contextlib
import os
import signal

from libs.logging import setup_logging

setup_logging(
    service_name="worker",
    log_format=os.getenv("LOG_FORMAT", "json"),
    level=os.getenv("LOG_LEVEL", "INFO"),
)

import structlog  # noqa: E402
from src.database.core import AsyncSessionLocal, engine  # noqa: E402
from src.jobs.runner import run_jobs  # noqa: E402
from src.realtime.publisher import realtime_publisher  # noqa: E402
from src.realtime.relay import OutboxRelay  # noqa: E402

logger = structlog.get_logger()


async def main() -> None:
    # The first process in a container ignores SIGTERM unless it says otherwise,
    # and Docker then kills it after ten seconds.
    running = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, running.cancel)

    await realtime_publisher.start()
    relay = OutboxRelay(engine, AsyncSessionLocal, realtime_publisher)
    logger.info("Worker started")
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(relay.run(), name="relay")
            group.create_task(run_jobs(AsyncSessionLocal), name="jobs")
    finally:
        await realtime_publisher.disconnect()
        await engine.dispose()
        logger.info("Worker stopped")


if __name__ == "__main__":
    with contextlib.suppress(asyncio.CancelledError):
        asyncio.run(main())
