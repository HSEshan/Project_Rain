"""The `READY` frame: what a client needs to draw its conversation list.

Always the first frame on a socket. It answers what the client otherwise asks
rest_api for (channels, who is in each DM, read states) plus who is in each
call, using the same queries (`libs.db.conversations`).

The socket is registered before the snapshot is read and its events are held
until the snapshot is sent, so every change is in the snapshot, in an event
after it, or in both. Both is harmless: handlers apply by number or refetch.
"""

import asyncio

import structlog
from libs.db import CALLABLE_CHANNEL_TYPES, DIRECT_CHANNEL_TYPES, ChannelType
from libs.db.conversations import (
    ChannelResponse,
    ReadState,
    get_channel_participants,
    get_read_states,
    get_user_channels,
)
from libs.rediskeys import RediKeys
from redis.asyncio import Redis
from src.database.config import AsyncSessionLocal

logger = structlog.get_logger()

READY = "ready"

# Shorter than the client waits before it asks rest_api instead
# (`frontend/src/shared/snapshot.ts`).
SNAPSHOT_TIMEOUT_SECONDS = 2
# Snapshots read at once. The pool also persists messages, and after a restart
# every client reconnects together. Those that cannot get a turn in time send
# their client to rest_api.
MAX_CONCURRENT_SNAPSHOTS = 4
_slots = asyncio.Semaphore(MAX_CONCURRENT_SNAPSHOTS)
# Holds each read until it ends: asyncio keeps only weak references to tasks.
_reads: set[asyncio.Task] = set()


async def ready_frame(user_id: str, redis: Redis) -> dict:
    """Without a snapshot, on an error or a timeout, the client asks rest_api.

    The read is a task of its own because `asyncio.timeout` would not be a limit
    here: a cancelled query still waits for its connection to close, which takes
    far longer when Postgres has stopped answering. The read keeps its slot
    until then, so stuck connections stay bounded too.
    """
    read = asyncio.create_task(_read_in_turn(user_id, redis))
    _reads.add(read)
    read.add_done_callback(_reads.discard)
    try:
        await asyncio.wait({read}, timeout=SNAPSHOT_TIMEOUT_SECONDS)
    finally:
        timed_out = not read.done()
        if timed_out:
            read.cancel()
    if timed_out:
        logger.warning("Snapshot timed out", user=user_id)
    return {"event_type": READY, "snapshot": None if timed_out else read.result()}


async def _read_in_turn(user_id: str, redis: Redis) -> dict | None:
    async with _slots:
        try:
            return await _read(user_id, redis)
        except Exception:
            logger.exception("Snapshot failed", user=user_id)
            return None


async def _read(user_id: str, redis: Redis) -> dict:
    async with AsyncSessionLocal() as db:
        # One view for every query. Otherwise a message committed between two of
        # them could be in the unread count but not in `last_message_seq`, and
        # the client would count it again when its event arrives.
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        rows = await get_user_channels(db, user_id)
        states = await get_read_states(db, user_id)
        participants = await get_channel_participants(
            db, user_id, _ids(rows, DIRECT_CHANNEL_TYPES)
        )
    return {
        "channels": [
            ChannelResponse.model_validate(row).model_dump(mode="json") for row in rows
        ],
        "read_states": [ReadState(**state).model_dump(mode="json") for state in states],
        "participants": {
            str(channel_id): [str(member) for member in members]
            for channel_id, members in participants.items()
        },
        "voice_rosters": await _rosters(redis, _ids(rows, CALLABLE_CHANNEL_TYPES)),
    }


def _ids(channels: list, types: frozenset[ChannelType]) -> list[str]:
    return [str(channel.id) for channel in channels if channel.type in types]


async def _rosters(redis: Redis, channel_ids: list[str]) -> dict[str, list[str]]:
    """Who is in each call. Empty ones too: that is how a client drops a stale roster."""
    if not channel_ids:
        return {}
    pipe = redis.pipeline(transaction=False)
    for channel_id in channel_ids:
        pipe.smembers(RediKeys.channel_voice_members(channel_id))
    return {
        channel_id: sorted(member.decode() for member in members)
        for channel_id, members in zip(channel_ids, await pipe.execute())
    }
