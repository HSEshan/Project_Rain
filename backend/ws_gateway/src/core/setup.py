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
# Events handed to the sockets at once. Bounds what one batch adds to a socket's
# queue before other work gets a turn.
DELIVERY_BATCH = 200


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
    """Close ended sessions' sockets and re-read every connected user's channels,
    every `interval` seconds until cancelled. Never raises; same failure rule as
    `reassert_loop`: an error is logged and the next pass tries again. Waits
    first, like the reassert."""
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


async def watch_grpc_server(server, heartbeat, redis_manager, endpoint):
    try:
        await server.wait_for_termination()
    except asyncio.CancelledError:
        if not websocket_manager.delivery_available:
            raise
        logger.error("gRPC server wait cancelled unexpectedly")
    except Exception:
        logger.exception("gRPC server failed")
    else:
        if not websocket_manager.delivery_available:
            return  # Normal shutdown.
        logger.error("gRPC server terminated unexpectedly")

    websocket_manager.delivery_available = False
    heartbeat.cancel()
    await asyncio.gather(heartbeat, return_exceptions=True)
    try:
        await redis_manager.delete_gateway_heartbeat(endpoint)
    except Exception:
        logger.exception("Could not remove the failed gateway heartbeat")
    # Clients reconnect, to another gateway or to this one once it is back.
    await asyncio.gather(
        *(
            socket.close(code=1013)
            for sockets in websocket_manager.clients.values()
            for socket in sockets
        ),
        return_exceptions=True,
    )
    # Nothing restarts a container for being unhealthy, only for exiting. Uvicorn
    # takes this as a normal stop, so accepted messages are still drained.
    signal.raise_signal(signal.SIGTERM)


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_manager = RedisManager()
    await redis_manager.connect(
        settings.REDIS_HOST, settings.REDIS_PORT, settings.REDIS_DB
    )
    tasks = []
    server = None
    websocket_manager.delivery_available = False
    try:
        websocket_manager.set_redis_manager(redis_manager)
        endpoint = settings.GRPC_ENDPOINT
        server = await serve_grpc_server(settings.GRPC_PORT)
        # Say out loud what this instance thinks other services should reach it on.
        # It is the first thing to check when a replica's events go missing.
        logger.info(
            "Advertising gRPC endpoint",
            endpoint=endpoint,
            explicit=bool(settings.GRPC_ADVERTISE_HOST),
        )
        websocket_manager.set_grpc_endpoint(endpoint)
        bus = FanoutBus(
            bus_client(settings.REDIS_HOST, settings.REDIS_PORT, settings.REDIS_DB),
            on_restored=websocket_manager.catch_up,
        )
        websocket_manager.set_bus(bus)
        event_dispatcher.set_websocket_manager(websocket_manager)
        tasks.append(asyncio.create_task(bus.run()))
        tasks.append(asyncio.create_task(delivery_loop(bus)))
        configure_fd_limits(asyncio.get_running_loop())
        # Written once before accepting anything, so no socket is ever routed to an
        # endpoint the consumer could mistake for a dead one.
        await redis_manager.set_gateway_heartbeat(
            endpoint, HEARTBEAT_TTL_SECONDS
        )
        websocket_manager.delivery_available = True
        heartbeat = asyncio.create_task(heartbeat_loop(redis_manager, endpoint))
        tasks.append(heartbeat)
        tasks.append(
            asyncio.create_task(
                watch_grpc_server(server, heartbeat, redis_manager, endpoint)
            )
        )
        tasks.append(asyncio.create_task(reassert_loop()))
        tasks.append(asyncio.create_task(recheck_loop()))
        event_queue.set_event_dispatcher(event_dispatcher)
        await event_queue.start_batch_processor()
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as e:
            logger.error(f"Failed to connect to database: {e}")
            raise e

        if not websocket_manager.delivery_available:
            raise RuntimeError("gRPC server stopped during startup")
        yield
    finally:
        websocket_manager.delivery_available = False
        # ASGI has stopped reading sockets. Keep Redis up through the drain.
        deadline = asyncio.get_running_loop().time() + 8
        try:
            async with asyncio.timeout_at(deadline):
                if server is not None:
                    try:
                        await asyncio.gather(
                            server.stop(None), event_queue.stop_batch_processor()
                        )
                    finally:
                        await stop_tasks(*tasks)
                    try:
                        await redis_manager.delete_gateway_heartbeat(endpoint)
                    except Exception:
                        logger.exception("Could not remove the gateway heartbeat on shutdown")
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
    if not websocket_manager.delivery_available:
        raise HTTPException(status_code=503, detail="Delivery unavailable")
    return {"status": "ok"}


def create_app() -> FastAPI:
    # One websocket and a health check: no API docs to publish
    app = FastAPI(lifespan=lifespan, openapi_url=None)
    app.include_router(health_router)
    app.include_router(websocket_router)
    return app
