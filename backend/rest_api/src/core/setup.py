import shutil
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from libs.db import OutboxEvent, generate_timestamp
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from src.api.routes import master_router
from src.core.config import ENVIRONMENT, settings
from src.core.utils import shutdown_event, startup_event
from src.database.core import get_db
from src.realtime.publisher import realtime_publisher


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[Any, None]:
    try:
        await startup_event()
        yield
    finally:
        await shutdown_event()


health_router = APIRouter(tags=["Health Check"])


@health_router.get("/health", status_code=status.HTTP_200_OK)
def read_root():
    # Still 200 when Redis is missing: the API serves without it, and the
    # compose healthchecks (which only look at the status code) gate other
    # services on this. The body says what is degraded.
    if not realtime_publisher.available:
        return {"status": "degraded", "redis": "unavailable"}
    return {"status": "OK"}


# Postgres stops accepting writes on a full disk. Well before that.
DISK_FULL_PERCENT = 85


@health_router.get("/health/disk")
def disk_health(response: Response):
    """For the uptime check. Containers share the host's disk, so `/` is it."""
    disk = shutil.disk_usage("/")
    if disk.used / disk.total * 100 >= DISK_FULL_PERCENT:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "nearly full"}
    return {"status": "OK"}


# Normally milliseconds. This long means the worker, or Redis, is down.
RELAY_LATE = timedelta(seconds=30)


@health_router.get("/health/realtime")
async def realtime_health(response: Response, db: AsyncSession = Depends(get_db)):
    """For the uptime check: whether saved events are being sent."""
    oldest = await db.scalar(select(func.min(OutboxEvent.created_at)))
    if oldest and generate_timestamp() - oldest > RELAY_LATE:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "events are not being sent"}
    return {"status": "OK"}


async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """422s without the value that failed.

    FastAPI's default handler echoes the offending input back in each error, so
    a rejected registration returned the submitted **password in plaintext** in
    its own error body. It only ever goes to the person who typed it, but it
    also lands in whatever that browser logs, and a password has no business
    being in an error payload at all.

    `type`, `loc` and `msg` are kept, which is everything a client needs to say
    what went wrong and about which field.
    """
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": [
                {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
                for error in exc.errors()
            ]
        },
    )


def create_app() -> FastAPI:
    # The docs flag has to be passed to the constructor. FastAPI registers the
    # /docs, /redoc and /openapi.json routes during __init__, so assigning
    # app.docs_url = None afterwards left every one of them serving — DOCS=false
    # looked like it worked and disabled nothing.
    #
    # Never in production, whatever DOCS says: a map of the API helps nobody there.
    docs = settings.DOCS and settings.ENVIRONMENT is not ENVIRONMENT.PRODUCTION
    app = FastAPI(
        lifespan=lifespan,
        log_level="debug",
        title="Project Rain API",
        description="API for Project Rain",
        version="0.5.0",
        root_path="/api",
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(health_router)
    app.include_router(master_router)
    app.add_middleware(
        CORSMiddleware,
        # An explicit list, never "*": see CORS_ALLOWED_ORIGINS in config.py
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app
