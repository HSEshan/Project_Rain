import asyncio
import time
from contextlib import asynccontextmanager

import structlog
from fastapi import APIRouter, FastAPI
from sqlalchemy import text
from src.api.router import router as websocket_router
from src.core.capacity import (
    fd_reserve,
    fd_soft_limit,
    install_fd_exhaustion_handler,
    resolve_socket_cap,
)
from src.core.config import settings
from src.database.config import engine
from src.event.event_dispatcher import event_dispatcher
from src.event.event_queue import event_queue
from src.grpc.grpc_server import serve_grpc_server
from src.redis.redis_manager import RedisManager
from src.websocket.manager import websocket_manager

logger = structlog.get_logger()

# A gateway proves it is alive by keeping this key fresh. Short enough that a
# crashed gateway's routes are pruned on the first failed delivery after about
# fifteen seconds; the refresh is a third of it, so one slow Redis round trip
# does not make a live gateway look dead.
HEARTBEAT_TTL_SECONDS = 15
HEARTBEAT_INTERVAL_SECONDS = 5
# Pause between two passes of writing this gateway's routes again. A route the
# consumer pruned by mistake, or that a Redis restart lost, comes back within
# it (plus the length of a pass). `USER_ROUTE_TTL_SECONDS` is three of these.
REASSERT_INTERVAL_SECONDS = 30
# Pause between two membership rechecks (`WebsocketManager.recheck_memberships`):
# a removal whose `channels_changed` event was lost stops delivering within about
# this long, rather than when the token expires. Its own task, not part of the
# reassert pass, so a slow Postgres can never delay route writes past their TTL.
MEMBERSHIP_RECHECK_INTERVAL_SECONDS = 60


async def heartbeat_loop(redis_manager: RedisManager, endpoint: str) -> None:
    """Refresh this gateway's heartbeat until cancelled. Never raises.

    Only the heartbeat: one SET per beat, so its period does not depend on how
    many users this gateway holds. Reassert used to run in here every sixth
    beat, and at 10,000 users with 30 channels each a pass outlived the TTL,
    so a busy gateway could look dead to the consumer (Phase 23). It is
    `reassert_loop` now.

    A detached task, which AGENTS.md warns about, and the reason it catches and
    logs every failure itself: there is nobody awaiting it to hear one. A Redis
    outage costs the heartbeat, which only matters if a delivery to this gateway
    also fails, and the next refresh after the outage restores it.
    """
    while True:
        try:
            await redis_manager.set_gateway_heartbeat(endpoint, HEARTBEAT_TTL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Gateway heartbeat failed", endpoint=endpoint)
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)


async def reassert_loop(interval: float = REASSERT_INTERVAL_SECONDS) -> None:
    """Re-write this gateway's routes every `interval` seconds until cancelled.
    Never raises; see `WebsocketManager.reassert_routes`.

    Waits first: every route was written moments ago, by its connect. The pause
    is measured from the end of a pass, so passes never overlap however slow
    one is. Same failure rule as the heartbeat: a Redis error (a 5 s socket
    timeout included) is logged and the next pass tries again.
    """
    while True:
        await asyncio.sleep(interval)
        started = time.monotonic()
        try:
            await websocket_manager.reassert_routes()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Route reassert failed")
            continue
        elapsed = time.monotonic() - started
        if elapsed > interval:
            logger.warning(
                "Route reassert took longer than its interval",
                seconds=round(elapsed, 1),
                users=len(websocket_manager.clients),
            )


async def recheck_loop(interval: float = MEMBERSHIP_RECHECK_INTERVAL_SECONDS) -> None:
    """Re-read every connected user's channels every `interval` seconds until
    cancelled. Never raises; same failure rule as `reassert_loop`: an error is
    logged and the next pass tries again. Waits first, like the reassert."""
    while True:
        await asyncio.sleep(interval)
        started = time.monotonic()
        try:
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_manager = RedisManager()
    await redis_manager.connect(
        settings.REDIS_HOST, settings.REDIS_PORT, settings.REDIS_DB
    )
    tasks = []
    try:
        websocket_manager.set_redis_manager(redis_manager)
        tasks.append(asyncio.create_task(serve_grpc_server(settings.GRPC_PORT)))
        # Say out loud what this instance thinks other services should reach it on.
        # It is the first thing to check when a replica's events go missing.
        logger.info(
            "Advertising gRPC endpoint",
            endpoint=settings.GRPC_ENDPOINT,
            explicit=bool(settings.GRPC_ADVERTISE_HOST),
        )
        websocket_manager.set_grpc_endpoint(settings.GRPC_ENDPOINT)
        configure_fd_limits(asyncio.get_running_loop())
        # Written once before accepting anything, so no socket is ever routed to an
        # endpoint the consumer could mistake for a dead one.
        await redis_manager.set_gateway_heartbeat(
            settings.GRPC_ENDPOINT, HEARTBEAT_TTL_SECONDS
        )
        tasks.append(
            asyncio.create_task(heartbeat_loop(redis_manager, settings.GRPC_ENDPOINT))
        )
        tasks.append(asyncio.create_task(reassert_loop()))
        tasks.append(asyncio.create_task(recheck_loop()))
        event_queue.set_event_dispatcher(event_dispatcher)
        event_dispatcher.set_redis_manager(redis_manager)
        event_dispatcher.set_websocket_manager(websocket_manager)
        await event_queue.start_batch_processor()
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as e:
            logger.error(f"Failed to connect to database: {e}")
            raise e

        yield
    finally:
        # ASGI has stopped reading sockets. Keep Redis up through the drain.
        try:
            async with asyncio.timeout(8):
                await event_queue.stop_batch_processor()
                await stop_tasks(*tasks)
                try:
                    await redis_manager.delete_gateway_heartbeat(settings.GRPC_ENDPOINT)
                except Exception:
                    logger.exception("Could not remove the gateway heartbeat on shutdown")
        except TimeoutError:
            logger.error("Gateway shutdown timed out")
        finally:
            try:
                async with asyncio.timeout(1):
                    await redis_manager.disconnect()
            except TimeoutError:
                logger.error("Redis disconnect timed out")


def configure_fd_limits(loop: asyncio.AbstractEventLoop) -> int | None:
    """Set the gateway's socket ceiling and the loop's `EMFILE` handler
    (`core/capacity.py`). Returns the ceiling; None is no ceiling."""
    fd_limit = fd_soft_limit()
    cap = resolve_socket_cap(settings.MAX_OPEN_SOCKETS, fd_limit)
    websocket_manager.max_open_sockets = cap
    install_fd_exhaustion_handler(
        loop, open_sockets=lambda: websocket_manager.open_sockets
    )
    # The EMFILE handler only sees accept failures on the stdlib loop. Under
    # uvloop libuv drops those connections silently, so say which applies.
    stdlib_loop = isinstance(loop, asyncio.BaseEventLoop)
    logger.info(
        "Socket ceiling",
        ceiling=cap,
        fd_limit=fd_limit,
        loop=type(loop).__module__,
        accept_emfile=(
            "logged" if stdlib_loop else "dropped silently by libuv, ceiling only"
        ),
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
    return {"status": "ok"}


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.include_router(health_router)
    app.include_router(websocket_router)
    return app
