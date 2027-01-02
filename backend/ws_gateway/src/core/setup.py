import asyncio
import signal
import time
from contextlib import asynccontextmanager

import structlog
from fastapi import APIRouter, FastAPI, HTTPException
from libs.event.bus import FanoutBus, bus_client
from libs.event.schema import Event
from pydantic import ValidationError
from sqlalchemy import text
from src.api.routes import router as websocket_router
from src.core.capacity import (
    fd_reserve,
    fd_soft_limit,
    install_fd_exhaustion_handler,
    resolve_socket_cap,
)
from src.core.config import settings
from src.core.metrics import serve_metrics
from src.database.core import engine
from src.event.dispatcher import event_dispatcher
from src.event.queue import DRAIN_SECONDS, event_queue
from src.redis.manager import RedisManager
from src.websocket.manager import websocket_manager

logger = structlog.get_logger()

# Pause between two membership rechecks (`WebsocketManager.recheck_memberships`):
# a removal whose `channels_changed` event was lost stops delivering within about
# this long, rather than when the token expires.
MEMBERSHIP_RECHECK_INTERVAL_SECONDS = 60
# Events handed to the sockets at once. Bounds what one batch adds to a socket's
# queue before other work gets a turn.
DELIVERY_BATCH = 200

# Docker allows 10s: 1s Uvicorn + 6s lifespan (5s drain), plus the time Uvicorn takes to log each
# task it cancels (250 on a slow CPU: about 3s). Raise stop_grace_period before raising these.
CLOSE_SECONDS = 0.5
SHUTDOWN_SECONDS = DRAIN_SECONDS + 1


async def recheck_loop(interval: float = MEMBERSHIP_RECHECK_INTERVAL_SECONDS) -> None:
    """Close ended sessions' sockets and re-read every connected user's channels,
    every `interval` seconds until cancelled. Never raises: nobody awaits it to
    hear one, so an error is logged and the next pass tries again. Waits first:
    every connect has just read what this would."""
    while True:
        await asyncio.sleep(interval)
        started = time.monotonic()
        try:
            # First, and in Redis only, so a slow Postgres does not hold it up
            await websocket_manager.recheck_sessions()
            await websocket_manager.recheck_memberships()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Membership recheck failed")
            continue
        elapsed = time.monotonic() - started
        if elapsed > interval:
            logger.warning(
                "Membership recheck took longer than its interval",
                seconds=round(elapsed, 1),
                users=len(websocket_manager.clients),
            )


async def delivery_loop(bus: FanoutBus) -> None:
    """Hand what the bus received to the sockets, until cancelled."""
    while True:
        raw = [await bus.messages.get()]
        while len(raw) < DELIVERY_BATCH and not bus.messages.empty():
            raw.append(bus.messages.get_nowait())
        events = []
        for data in raw:
            try:
                events.append(Event.model_validate_json(data))
            except ValidationError:
                logger.warning("Malformed event on the bus, skipping it")
        try:
            await event_dispatcher.send_events_to_clients(events)
        except Exception:
            logger.exception("Delivery failed", events=len(events))


async def watch_delivery(*tasks: asyncio.Task) -> None:
    """Neither the bus nor the delivery loop ends by itself, whatever Redis does.
    If one has, nothing arrives here any more, so stop rather than look alive."""
    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    if not websocket_manager.delivery_available:
        return  # Normal shutdown.
    for task in done:
        logger.error(
            "Delivery stopped unexpectedly",
            exc_info=None if task.cancelled() else task.exception(),
        )
    websocket_manager.delivery_available = False
    # Clients reconnect, to another gateway or to this one once it is back.
    closing = [
        asyncio.create_task(socket.close(code=1013))
        for sockets in websocket_manager.clients.values()
        for socket in sockets
    ]
    if closing:
        # Don't wait for cancellation on a transport that can't flush.
        for task in closing:
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        _, pending = await asyncio.wait(closing, timeout=CLOSE_SECONDS)
        for task in pending:
            task.cancel()
    # Nothing restarts a container for being unhealthy, only for exiting. Uvicorn
    # takes this as a normal stop, so accepted messages are still drained.
    signal.raise_signal(signal.SIGTERM)


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_manager = RedisManager()
    await redis_manager.connect(settings.REDIS_HOST, settings.REDIS_PORT, settings.REDIS_DB)
    tasks = []
    metrics = None
    websocket_manager.delivery_available = False
    try:
        websocket_manager.set_redis_manager(redis_manager)
        bus = FanoutBus(
            bus_client(settings.REDIS_HOST, settings.REDIS_PORT, settings.REDIS_DB),
            on_restored=websocket_manager.catch_up,
        )
        websocket_manager.set_bus(bus)
        event_dispatcher.set_websocket_manager(websocket_manager)
        tasks.append(asyncio.create_task(bus.run()))
        tasks.append(asyncio.create_task(delivery_loop(bus)))
        websocket_manager.delivery_available = True
        tasks.append(asyncio.create_task(watch_delivery(*tasks)))
        configure_fd_limits(asyncio.get_running_loop())
        tasks.append(asyncio.create_task(recheck_loop()))
        event_queue.set_event_dispatcher(event_dispatcher)
        await event_queue.start_batch_processor()
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as e:
            logger.error(f"Failed to connect to database: {e}")
            raise e

        if settings.METRICS_PORT:
            metrics = await serve_metrics(
                settings.METRICS_PORT, lambda: websocket_manager.open_sockets
            )
        if not websocket_manager.delivery_available:
            raise RuntimeError("Delivery stopped during startup")
        yield
    finally:
        if metrics:
            metrics.close()
        websocket_manager.delivery_available = False
        # ASGI has stopped reading sockets. Keep Redis up through the drain.
        deadline = asyncio.get_running_loop().time() + SHUTDOWN_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                try:
                    await event_queue.stop_batch_processor()
                finally:
                    await stop_tasks(*tasks)
        except TimeoutError:
            logger.error("Gateway shutdown timed out")
        finally:
            try:
                async with asyncio.timeout_at(min(deadline, asyncio.get_running_loop().time() + 1)):
                    await redis_manager.disconnect()
            except TimeoutError:
                logger.error("Redis disconnect timed out")


def configure_fd_limits(loop: asyncio.AbstractEventLoop) -> int | None:
    """Set the gateway's socket ceiling and the loop's `EMFILE` handler
    (`core/capacity.py`). Returns the ceiling; None is no ceiling."""
    fd_limit = fd_soft_limit()
    cap = resolve_socket_cap(settings.MAX_OPEN_SOCKETS, fd_limit)
    websocket_manager.max_open_sockets = cap
    install_fd_exhaustion_handler(loop, open_sockets=lambda: websocket_manager.open_sockets)
    # The EMFILE handler only sees accept failures on the stdlib loop. Under
    # uvloop libuv drops those connections silently, so say which applies.
    stdlib_loop = isinstance(loop, asyncio.BaseEventLoop)
    logger.info(
        "Socket ceiling",
        ceiling=cap,
        fd_limit=fd_limit,
        loop=type(loop).__module__,
        accept_emfile=("logged" if stdlib_loop else "dropped silently by libuv, ceiling only"),
    )
    if cap is not None and fd_limit is not None and cap > fd_limit - fd_reserve(fd_limit):
        logger.warning(
            "MAX_OPEN_SOCKETS leaves too few descriptors for everything else",
            ceiling=cap,
            fd_limit=fd_limit,
            reserve=fd_reserve(fd_limit),
        )
    return cap


async def stop_tasks(*tasks: asyncio.Task) -> None:
    """Cancel background loops and wait until each has finished."""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


health_router = APIRouter(tags=["health"])


@health_router.get("/health")
async def health_check():
    if not websocket_manager.delivery_available:
        raise HTTPException(status_code=503, detail="Delivery unavailable")
    return {"status": "ok"}


def create_app() -> FastAPI:
    # One websocket and a health check: no API docs to publish
    app = FastAPI(lifespan=lifespan, openapi_url=None)
    app.include_router(health_router)
    app.include_router(websocket_router)
    return app
