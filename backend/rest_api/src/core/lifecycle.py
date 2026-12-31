import asyncio

import structlog
from src.core.config import settings
from src.database.core import engine
from src.database.migrate import run_migrations
from src.prepare import seed_demo_account, wait_for_database, wait_for_schema
from src.realtime.publisher import realtime_publisher

logger = structlog.get_logger()


async def startup_event():
    await wait_for_database(engine)
    if settings.PREPARE_ON_START:
        await run_migrations(engine)
    else:
        await wait_for_schema(engine)

    from src.media.storage import check_media_writable

    await asyncio.to_thread(check_media_writable)

    # Best effort: a missing Redis degrades realtime updates, it does not stop
    # the API from serving. If it is not up yet, the publisher keeps retrying in
    # the background rather than staying disconnected until the next restart.
    await realtime_publisher.start()

    if settings.PREPARE_ON_START and settings.DEMO_ENABLED:
        await seed_demo_account()

    logger.info("Startup Successful")


async def shutdown_event():
    await realtime_publisher.disconnect()
    await asyncio.sleep(1)
    logger.info("Shutdown Successful")
