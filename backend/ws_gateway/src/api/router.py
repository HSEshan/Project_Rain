import asyncio

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from libs.rate_limit import hit
from libs.sessions import is_revoked
from src.auth.models import CurrentUser
from src.auth.service import access_token_from, get_current_user_ws
from src.core.config import settings
from src.event.event_queue import event_queue
from src.message.ingest import (
    MESSAGE_RATE,
    build_client_event,
    parse_client_frame,
    rate_limited_frame,
    refused_id,
)
from src.websocket.manager import seconds_until, websocket_manager
from src.websocket.resume import resume_request, resumed_frame
from src.websocket.snapshot import ready_frame

logger = structlog.get_logger()

router = APIRouter(tags=["websocket", "gateway"])

# People let in at once; the rest wait in line, before the socket is accepted, so
# their browser is simply still connecting. After a restart everyone comes back
# within a second. Served all together they were all late, and most waited longer
# for their snapshot than it is worth, so they asked rest_api for everything
# instead (`backend/tests/load/README.md`, "Everyone at once").
MAX_CONNECTING = 4
# Then the browser tries again by itself, with a growing pause. Below the 60 s
# after which a proxy in front gives up on the request.
MAX_WAIT_IN_LINE_SECONDS = 30
# A connect stuck on a database that stopped answering keeps trying, but no longer
# holds up the line: a handful of those would shut everyone else out.
MAX_TURN_SECONDS = 5
_turns = asyncio.Semaphore(MAX_CONNECTING)


@router.websocket("/")
async def websocket_endpoint(websocket: WebSocket):
    current_user = await get_current_user_ws(access_token_from(websocket))

    # Everything after authentication sits inside one try/finally, so however
    # the handler ends (a disconnect, a junk frame, an exception in
    # `add_client` after the socket was accepted and registered, a Redis error)
    # this socket is unregistered. Before, only `WebSocketDisconnect` reached
    # `remove_client`: a single binary frame raised `KeyError` out of
    # `receive_text()` and left a dead socket in `clients` for good. `remove_client` is a no-op for a
    # socket that was never registered (the socket cap below).
    try:
        if not await _let_in(websocket, current_user):
            return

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
                        current_user.limit_key,
                    )
                    if not decision.allowed:
                        websocket_manager.enqueue_frame(
                            websocket,
                            rate_limited_frame(
                                current_user.id, decision.retry_after, refused_id(data)
                            ),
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


async def _let_in(websocket: WebSocket, current_user: CurrentUser) -> bool:
    """Register the socket and send `READY`. False when it was refused."""
    try:
        async with asyncio.timeout(MAX_WAIT_IN_LINE_SECONDS):
            await _turns.acquire()
    except TimeoutError:
        logger.warning("Waited too long to connect", user=current_user.id)
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return False

    holding = True

    def end_turn():
        nonlocal holding
        if holding:
            holding = False
            _turns.release()

    timer = asyncio.get_running_loop().call_later(MAX_TURN_SECONDS, end_turn)
    try:
        if not await websocket_manager.add_client(
            current_user=current_user, websocket=websocket, hold=True
        ):
            return False
        redis = websocket_manager.redis_manager.redis
        # After registering, not before: a session that ends from here on finds
        # this socket (`close_session`), and one that ended earlier is listed.
        if await is_revoked(redis, current_user.session_id):
            websocket_manager.close_session(current_user.id, current_user.session_id)
        else:
            websocket_manager.send_first(
                websocket, await ready_frame(current_user.id, redis)
            )
        return True
    finally:
        timer.cancel()
        end_turn()
