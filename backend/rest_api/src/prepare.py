"""Bring the database to what this version of the code expects, then stop.

    python -m src.prepare

The API does this itself on start, unless PREPARE_ON_START is off because
several copies of it run. Then this runs once per release, as the `prepare`
job in `k8s/`.
"""

import asyncio
import os

import structlog
from libs.logging import setup_logging
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.core.config import settings
from src.database.core import AsyncSessionLocal, engine
from src.database.migrate import at_head, run_migrations

logger = structlog.get_logger()


async def wait_for_database(engine: AsyncEngine) -> None:
    attempts = 5
    for attempt in range(1, attempts + 1):
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            logger.info("Database connection verified")
            return
        except Exception as e:
            logger.error("Database connection failed", attempt=attempt, error=e)
            if attempt == attempts:
                raise
            await asyncio.sleep(2)


async def wait_for_schema(engine: AsyncEngine, seconds: int = 60) -> None:
    """Until the job has migrated. Raises if it never does."""
    for elapsed in range(seconds + 1):
        if elapsed:
            await asyncio.sleep(1)
        if await at_head(engine):
            return
    raise RuntimeError("The database is not at this version's schema: did the prepare job run?")


async def seed_demo_account() -> None:
    """Failing to seed the demo must not stop real accounts from being served."""
    from src.demo.seed import seed_demo

    try:
        await seed_demo(AsyncSessionLocal)
    except Exception:
        logger.exception("Demo seeding failed, continuing without it")


async def main() -> None:
    try:
        await wait_for_database(engine)
        await run_migrations(engine)
        if settings.DEMO_ENABLED:
            await seed_demo_account()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    setup_logging(
        service_name="prepare",
        log_format=os.getenv("LOG_FORMAT", "json"),
        level=os.getenv("LOG_LEVEL", "INFO"),
    )
    asyncio.run(main())
