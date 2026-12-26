"""The `READY` frame: what a client needs to draw its conversation list.

Always the first frame on a socket. It answers what the client otherwise asks
rest_api for (channels, who is in each DM, read states) plus who is in each
call, using the same queries (`libs.db.conversations`).

The socket is registered before the snapshot is read and its events are held
until the snapshot is sent, so every change is in the snapshot, in an event
after it, or in both. Both is harmless: handlers apply by number or refetch.
"""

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
from src.database.bounded import read_in_time
from src.database.config import AsyncSessionLocal

READY = "ready"


async def ready_frame(user_id: str, redis: Redis) -> dict:
    """Without a snapshot, on an error or a timeout, the client asks rest_api."""
    snapshot = await read_in_time("Snapshot", user_id, lambda: _read(user_id, redis))
    # `keeps_ids`: this gateway stores a message under the id the client gave it,
    # so sending one again is safe. A tab newer than its gateway must not.
    return {"event_type": READY, "snapshot": snapshot, "keeps_ids": True}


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
