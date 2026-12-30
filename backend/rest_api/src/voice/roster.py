"""Who is currently in each voice channel.

**LiveKit is the source of truth and the only writer.** rest_api used to add and
remove entries around its own join/leave endpoints, which meant a browser that
refreshed, crashed, or was killed left a ghost in the list forever — and joining
a second channel then showed the user in both. The SFU already knows exactly who
is connected, so it tells us: `participant_joined` / `participant_left` /
`room_started` webhooks drive this set (see `routes.py`).

The set is still a cache rather than a query, because it has to be readable by
someone who has *not* joined the room — that is the whole point of showing a
roster under a channel in the sidebar.
"""

import structlog
from libs.rediskeys import RediKeys
from src.realtime.publisher import RealtimePublisher, realtime_publisher

logger = structlog.get_logger()


class VoiceRoster:
    def __init__(self, publisher: RealtimePublisher):
        # Shares the publisher's connection rather than opening a second one;
        # it has the same "Redis is down, degrade quietly" contract.
        self._publisher = publisher

    @property
    def _redis(self):
        return self._publisher.redis

    async def apply_change(
        self,
        channel_id: str,
        user_id: str,
        *,
        joined: bool,
        sid: str | None = None,
        joined_at_ms: int = 0,
    ) -> bool:
        """Return False for stale events that must not reach listeners."""
        if not self._redis:
            return True
        key = RediKeys.channel_voice_members(channel_id)
        # The gateway reads the set directly. Keep the current LiveKit
        # connection and its start time in a separate hash per room.
        sessions = f"{key}:sessions"

        async def update(pipe):
            joined_at = joined_at_ms
            current = await pipe.hget(sessions, user_id)
            if sid and current:
                started, stored = current.decode().split(":", 1)
                # A departed SID cannot join again. Keep its timestamp until
                # room cleanup so a late join from an older SID also loses.
                departed = stored.startswith("!")
                same = sid == stored.removeprefix("!")
                if same:
                    if departed and joined:
                        return False
                    joined_at = int(started) or joined_at_ms
                elif joined:
                    if joined_at_ms and joined_at_ms < int(started):
                        return False
                elif joined_at_ms <= int(started):
                    return False

            pipe.multi()
            if joined:
                pipe.sadd(key, user_id)
            else:
                pipe.srem(key, user_id)
            if sid:
                stored = sid if joined else f"!{sid}"
                pipe.hset(sessions, user_id, f"{joined_at}:{stored}")
            else:
                pipe.hdel(sessions, user_id)
            return True

        try:
            # WATCH retries if a join replaces the connection before EXEC.
            return await self._redis.transaction(update, sessions, value_from_callable=True)
        except Exception:
            logger.exception("Failed to update voice member", channel_id=channel_id)
            return True

    async def clear(self, channel_id: str) -> list[str]:
        """Empty the roster, returning who was in it.

        Called when LiveKit starts or finishes a room. `room_started` means the
        SFU believes nobody is in there, so anything we still hold is stale —
        this is what heals a roster that ghosted before webhooks existed.
        """
        if not self._redis:
            return []
        key = RediKeys.channel_voice_members(channel_id)
        try:
            pipe = self._redis.pipeline(transaction=True)
            pipe.smembers(key)
            pipe.delete(key, f"{key}:sessions")
            raw, _ = await pipe.execute()
            return sorted(member.decode() for member in raw)
        except Exception:
            logger.exception("Failed to clear voice members", channel_id=channel_id)
            return []

    async def members(self, channel_id: str) -> list[str] | None:
        """None when nobody can say, which is not the same as an empty room."""
        if not self._redis:
            return None
        try:
            raw = await self._redis.smembers(RediKeys.channel_voice_members(channel_id))
        except Exception:
            logger.exception("Failed to read voice members", channel_id=channel_id)
            return None
        return sorted(member.decode() for member in raw)

    async def sessions(self) -> dict[str, dict[str, tuple[str | None, int]]] | None:
        """Everyone in every roster, by room, each with their LiveKit connection
        and when it started. None when Redis cannot be read."""
        if not self._redis:
            return None
        found = {}
        try:
            async for raw_key in self._redis.scan_iter(
                match=RediKeys.channel_voice_members("*"), count=500
            ):
                key = raw_key.decode()
                pipe = self._redis.pipeline(transaction=True)
                pipe.smembers(key)
                pipe.hgetall(f"{key}:sessions")
                members, connections = await pipe.execute()
                room = key.split(":")[1]
                found[room] = {}
                for member in members:
                    started, _, sid = connections.get(member, b"0:").decode().partition(":")
                    found[room][member.decode()] = (sid or None, int(started))
        except Exception:
            logger.exception("Failed to read the voice rosters")
            return None
        return found


voice_roster = VoiceRoster(realtime_publisher)
