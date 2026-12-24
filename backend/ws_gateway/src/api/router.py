import asyncio

import structlog
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status
from libs.rate_limit import hit
from libs.sessions import is_revoked
from src.auth.service import access_token_from, get_current_user_ws
from src.core.config import settings
from src.event.event_queue import event_queue
from src.message.ingest import (
    MESSAGE_RATE,
    build_client_event,
    parse_client_frame,
    rate_limited_frame,
)
from src.websocket.manager import seconds_until, websocket_manager
from src.websocket.resume import resume_request, resumed_frame
from src.websocket.snapshot import ready_frame

logger = structlog.get_logger()

router = APIRouter(tags=["websocket", "gateway"])


@router.websocket("/")
async def websocket_endpoint(
    websocket: WebSocket, token: str | None = Query(default=None)
):
    current_user = await get_current_user_ws(access_token_from(websocket, token))

    # Everything after authentication sits inside one try/finally, so however
    # the handler ends (a disconnect, a junk frame, an exception in
    # `add_client` after the socket was accepted and registered, a Redis error)
    # this socket is unregistered. Before, only `WebSocketDisconnect` reached
    # `remove_client`: a single binary frame raised `KeyError` out of
    # `receive_text()` and left a dead socket in `clients` whose routes
    # `reassert_routes` kept alive for good. `remove_client` is a no-op for a
    # socket that was never registered (the socket cap below).
    try:
        if not await websocket_manager.add_client(
            current_user=current_user, websocket=websocket, hold=True
        ):
            return
        # After registering, not before: a session that ends from here on finds
        # this socket (`close_session`), and one that ended earlier is listed.
        if await is_revoked(
            websocket_manager.redis_manager.redis, current_user.session_id
        ):
            websocket_manager.close_session(current_user.id, current_user.session_id)
        else:
            websocket_manager.send_first(
                websocket,
                await ready_frame(
                    current_user.id, websocket_manager.redis_manager.redis
                ),
            )

        resumed = False
        while True:
            # The token is only checked on connect, so its `exp` is enforced
            # here: a socket may not outlive the token that opened it. A sign-out
            # closes it sooner (`close_session`); this bounds the rest, and the
            # client already answers 1008 by renewing and reconnecting
            # (`frontend/src/utils/WebsocketProvider.tsx`).
            try:
                message = await asyncio.wait_for(
                    websocket.receive(),
                    timeout=max(seconds_until(current_user.exp), 0),
                )
            except TimeoutError:
                logger.info(
                    "Access token expired, closing socket", user=current_user.id
                )
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION, reason="Token expired"
                )
                return

            if message["type"] == "websocket.disconnect":
                return

            # Closing takes a moment, longer if the client does not answer it.
            # Nothing an ended session sends meanwhile counts.
            if websocket_manager.session_ended(websocket):
                continue

            data = message.get("text")
            if data is None:
                # The protocol is JSON text frames only. A binary frame is not
                # something the client sends, so the socket is closed rather
                # than the frame silently skipped.
                logger.info("Non-text frame, closing socket", user=current_user.id)
                await websocket.close(
                    code=status.WS_1003_UNSUPPORTED_DATA, reason="Text frames only"
                )
                return

            try:
                # Not counted as a message: several tabs reconnecting would use
                # up the user's sends. Once per socket, so the connect rate
                # limit bounds it.
                if not resumed and (request := resume_request(data)):
                    resumed = True
                    websocket_manager.enqueue_frame(
                        websocket, await resumed_frame(current_user.id, request)
                    )
                    continue
                # Before parsing, so that junk is counted too: anything a client
                # sends is meant to be a message. Keyed on the account, not the
                # socket, or a second tab would double the limit.
                if settings.RATE_LIMIT_ENABLED:
                    decision = await hit(
                        websocket_manager.redis_manager.redis,
                        MESSAGE_RATE,
                        current_user.id,
                    )
                    if not decision.allowed:
                        websocket_manager.enqueue_frame(
                            websocket,
                            rate_limited_frame(current_user.id, decision.retry_after),
                        )
                        continue
                event = build_client_event(parse_client_frame(data), current_user.id)
                if event is None:
                    continue
                logger.debug("Received event", event_id=event.event_id)
                await event_queue.enqueue_event(event)
            except Exception as e:
                logger.error(f"Error processing event: {e}")

    except WebSocketDisconnect:
        pass
    finally:
        await websocket_manager.remove_client(current_user.id, websocket)
