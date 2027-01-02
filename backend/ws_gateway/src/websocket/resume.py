"""Catching a reconnecting client up on the messages it missed.

The client sends one frame with the last change number it holds per channel:

    {"event_type": "resume", "cursors": {"<channel id>": 41, ...}}

and gets one back, each feed exactly what `GET /channels/{id}/changes` answers:

    {"event_type": "resumed", "channels": {"<channel id>": {...feed}, ...}}

A channel left out is one to ask rest_api about: not the user's, past a limit
below, or the read failed. Nothing is replayed from memory. The numbers are in
Postgres, so any gateway can answer, however long the client was away.

The socket is registered by now, so a change is in a feed, in a live event, or
in both, and the client drops the copy.
"""

from typing import Any
from uuid import UUID

import orjson
from libs.db import Channel, ChannelMember
from libs.db.changes import ChangeFeed, read_changes
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.bounded import read_in_time
from src.database.core import AsyncSessionLocal
from src.message.ingest import parse_client_frame

RESUME = "resume"
RESUMED = "resumed"

# The same as the client's `MAX_RESUME_CHANNELS` and `CHANGES_PAGE_SIZE`.
MAX_CHANNELS = 100
MAX_CHANGES_PER_CHANNEL = 200
# A socket that cannot take a frame within `FRAME_TIMEOUT_SECONDS` is closed. A
# slow phone that missed a lot would be closed by its own answer, reconnect, and
# ask again for ever, so the answer stays small and rest_api has the rest.
MAX_ANSWER_BYTES = 64 * 1024
# The numbers' column is a signed 64-bit integer
_MAX_SEQ = 2**63 - 1


def resume_request(data: str) -> dict | None:
    """A client's text frame, if it is a resume. Junk is not, and never raises:
    the caller still has to count it."""
    if f'"{RESUME}"' not in data:
        return None  # nearly every frame, without parsing it twice
    try:
        frame = parse_client_frame(data)
    except (ValueError, RecursionError):
        return None
    if isinstance(frame, dict) and frame.get("event_type") == RESUME:
        return frame
    return None


async def resumed_frame(user_id: str, frame: dict) -> str:
    cursors = _valid_cursors(frame.get("cursors"))
    feeds = None
    if cursors:
        feeds = await read_in_time("Resume", user_id, lambda: _read(user_id, cursors))
    channels = {id_: orjson.Fragment(feed) for id_, feed in (feeds or {}).items()}
    return orjson.dumps({"event_type": RESUMED, "channels": channels}).decode()


async def _read(user_id: str, cursors: dict[str, int]) -> dict[str, str]:
    """The encoded feed for each channel there is room for."""
    feeds: dict[str, str] = {}
    room = MAX_ANSWER_BYTES - len(orjson.dumps({"event_type": RESUMED, "channels": {}}))
    async with AsyncSessionLocal() as db:
        # One view, so a head read here still holds for the rows read after it
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        for channel_id, head in (await _heads(db, user_id, list(cursors))).items():
            after = cursors[channel_id]
            if after == head:
                # Nothing missed, which is most channels after a short drop
                feed = ChangeFeed(changes=[], cursor=head, has_more=False)
            else:
                feed = await read_changes(db, channel_id, after, MAX_CHANGES_PER_CHANNEL)
            encoded = feed.model_dump_json()
            # Canonical UUID keys are ASCII. Count quotes, colon and any comma.
            room -= len(channel_id) + 3 + bool(feeds) + len(encoded.encode())
            if room < 0:
                break
            feeds[channel_id] = encoded
    return feeds


async def _heads(db: AsyncSession, user_id: str, channel_ids: list[str]) -> dict[str, int]:
    """The newest change number of each of these channels the user is in."""
    rows = await db.execute(
        select(Channel.id, Channel.last_seq)
        .join(ChannelMember, ChannelMember.channel_id == Channel.id)
        .where(ChannelMember.user_id == user_id, Channel.id.in_(channel_ids))
    )
    return {str(channel_id): head for channel_id, head in rows}


def _valid_cursors(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    cursors: dict[str, int] = {}
    for channel_id, after in value.items():
        if len(cursors) == MAX_CHANNELS:
            break
        # `type`, not `isinstance`: True is an int too
        if type(after) is not int or not 0 <= after <= _MAX_SEQ:
            continue
        try:
            cursors[str(UUID(channel_id))] = after
        except ValueError:
            continue
    return cursors
