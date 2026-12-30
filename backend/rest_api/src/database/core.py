from collections.abc import AsyncGenerator
from typing import Any

from libs.db import Base, create_engine, create_session_factory  # noqa: F401
from src.core.config import settings

engine = create_engine(settings.ASYNC_DB_URL)
AsyncSessionLocal = create_session_factory(engine)


# Dependency to get the database session
async def get_db() -> AsyncGenerator[Any, None]:
    async with AsyncSessionLocal() as db:
        yield db

