from unittest.mock import AsyncMock, Mock

from libs.rediskeys import RediKeys
from src.voice.roster import VoiceRoster
from tests.service_db import run


def test_leave_does_not_delete_a_new_set():
    redis = AsyncMock()
    pipe = Mock(hget=AsyncMock(return_value=None))

    async def transaction(callback, *keys, **kwargs):
        return await callback(pipe)

    redis.transaction.side_effect = transaction
    run(VoiceRoster(Mock(redis=redis)).apply_change("room", "a", joined=False))
    pipe.srem.assert_called_once_with(RediKeys.channel_voice_members("room"), "a")
    redis.scard.assert_not_called()
    redis.delete.assert_not_called()


def test_clear_returns_the_members_deleted_in_one_transaction():
    redis = AsyncMock(pipeline=Mock())
    pipe = redis.pipeline.return_value
    pipe.execute = AsyncMock(return_value=[{b"b", b"a"}, 1])
    assert run(VoiceRoster(Mock(redis=redis)).clear("room")) == ["a", "b"]
    key = RediKeys.channel_voice_members("room")
    redis.pipeline.assert_called_once_with(transaction=True)
    pipe.smembers.assert_called_once_with(key)
    pipe.delete.assert_called_once_with(key, f"{key}:sessions")


def test_departure_blocks_replayed_joins_until_a_new_connection():
    redis = Mock()
    pipe = Mock()
    sessions = {}
    members = {"a"}  # Already present at deploy, without a stored SID.
    pipe.hget = AsyncMock(side_effect=lambda key, user: sessions.get(user))
    pipe.hset.side_effect = lambda key, user, value: sessions.update({user: value.encode()})
    pipe.hdel.side_effect = lambda key, user: sessions.pop(user, None)
    pipe.sadd.side_effect = lambda key, user: members.add(user)
    pipe.srem.side_effect = lambda key, user: members.discard(user)

    async def transaction(callback, *keys, **kwargs):
        return await callback(pipe)

    redis.transaction = transaction
    roster = VoiceRoster(Mock(redis=redis))

    async def change(sid, timestamp, joined):
        return await roster.apply_change(
            "room", "a", joined=joined, sid=sid, joined_at_ms=timestamp
        )

    async def scenario():
        assert await change("first", 1, False)
        assert not members
        assert await change("second", 2, True)
        assert await change("second", 2, False)
        assert not await change("second", 2, True)
        assert not await change("first", 1, True)
        assert not members
        assert await change("third", 3, True)
        assert members == {"a"}
        # Lost join, then late delivery after the leave.
        assert await change("fourth", 4, False)
        assert not await change("fourth", 4, True)
        assert not members

    run(scenario())
