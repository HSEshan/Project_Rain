from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Both services ran an identical copy of this engine config. Keep one.
DEFAULT_ENGINE_KWARGS = {
    "echo": False,
    # Connections past `pool_size` are closed after one use, and opening one is a
    # sign-in and a new Postgres process. With 2, a burst of requests cost
    # rest_api nearly twice the CPU, and Postgres more than twice (2026-12-26).
    # 6, 10 and 15 measured the same. Each kept open is about 5 MB in Postgres.
    "pool_size": 6,
    "max_overflow": 11,
    "pool_timeout": 30,
    "pool_recycle": 1800,
    "pool_pre_ping": True,
}


def create_engine(async_db_url: str, **overrides) -> AsyncEngine:
    return create_async_engine(async_db_url, **{**DEFAULT_ENGINE_KWARGS, **overrides})


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
