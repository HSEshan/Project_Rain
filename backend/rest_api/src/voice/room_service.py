"""Telling LiveKit that someone has lost the right to be in a room.

The client leaves by itself when a channel stops being its own, but that is a
courtesy and not a control: a modified client would simply stay. Removal has to be
something the server does.

Best effort, like publishing, and for the same reason: by the time this runs the
transaction has committed, so an SFU outage must not turn a removal that happened
into a 500. It is logged, and the client's own departure still covers everyone who
has not gone out of their way to avoid it.

A removed participant's join token stays valid until it expires (`LIVEKIT_TOKEN_TTL_SECONDS`).
LiveKit does not revoke tokens, so a hostile client can connect again with the
one it holds. It cannot get a new one: `join` checks membership. And it does not
get to stay: the `participant_joined` webhook checks membership too
(`VoiceService.handle_participant_change`), removes a non-member again and never
puts them on the roster. What is left is the moment between their connect and
that webhook. A shorter token lifetime would narrow when this can happen at all;
the 6 h default is unchanged for now (review finding M2, 2026-11-28).
"""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import structlog
import jwt
from src.core.config import settings

logger = structlog.get_logger()

REQUEST_TIMEOUT_SECONDS = 3


def _admin_token(room: str | None = None) -> str:
    """For one room, or without one, for listing them."""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        payload={
            "iss": settings.LIVEKIT_API_KEY,
            "nbf": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=1)).timestamp()),
            # LiveKit's claim keys, see tokens.py. Scoped to the one room.
            "video": {"room": room, "roomAdmin": True, "roomCreate": True}
            if room
            else {"roomList": True},
        },
        key=settings.LIVEKIT_API_SECRET,
        algorithm="HS256",
    )


async def _call(
    client: httpx.AsyncClient, method: str, room: str, body: dict
) -> None:
    url = f"{settings.LIVEKIT_INTERNAL_URL}/twirp/livekit.RoomService/{method}"
    try:
        response = await client.post(
            url,
            json=body,
            headers={"Authorization": f"Bearer {_admin_token(room)}"},
        )
        # 404 is the room or participant having gone already, which is the outcome
        if response.status_code >= 400 and response.status_code != 404:
            logger.warning(
                "LiveKit refused a room change",
                method=method,
                status=response.status_code,
            )
    except httpx.HTTPError:
        logger.exception("Could not reach LiveKit", method=method)


async def _call_all(method: str, rooms: list[str], body_for) -> None:
    """Every room at once, so an SFU that is down costs one timeout and not one
    per room. Callers run this last, after publishing, so it delays nobody's news."""
    if not settings.LIVEKIT_API_SECRET or not rooms:
        return
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        await asyncio.gather(
            *(_call(client, method, room, body_for(room)) for room in rooms)
        )


async def remove_from_rooms(rooms: list[str], identity: str) -> None:
    """Disconnect someone from whichever of these rooms they are in.

    Asks about every room rather than reading the roster first. The roster fills
    from a webhook that only fires once a participant is fully active, so someone
    mid-connection, or a client that never finishes connecting, is not on it. A
    room they are not in is a 404, and a guild has few voice channels.
    """
    await _call_all(
        "RemoveParticipant", rooms, lambda room: {"room": room, "identity": identity}
    )


async def close_rooms(rooms: list[str]) -> None:
    """End these rooms for everyone in them, because their channels are gone."""
    await _call_all("DeleteRoom", rooms, lambda room: {"room": room})


async def _ask(method: str, body: dict, room: str | None = None) -> dict | None:
    """A question rather than an order. None when LiveKit gave no answer."""
    url = f"{settings.LIVEKIT_INTERNAL_URL}/twirp/livekit.RoomService/{method}"
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                url, json=body, headers={"Authorization": f"Bearer {_admin_token(room)}"}
            )
        if response.status_code == 404:
            return {}  # the room closed while we were asking
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("LiveKit did not answer", method=method, exc_info=True)
        return None


async def list_rooms() -> set[str] | None:
    answer = await _ask("ListRooms", {})
    return None if answer is None else {r["name"] for r in answer.get("rooms", ())}


async def list_participants(room: str) -> dict[str, tuple[str, int]] | None:
    """Everyone connected, each with their connection and when it started (ms)."""
    answer = await _ask("ListParticipants", {"room": room}, room)
    if answer is None:
        return None
    return {
        p["identity"]: (
            p["sid"],
            int(p.get("joined_at_ms") or 0) or int(p.get("joined_at") or 0) * 1000,
        )
        for p in answer.get("participants", ())
        if p.get("state") == "ACTIVE"
    }
