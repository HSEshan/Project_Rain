from unittest.mock import AsyncMock, Mock

from libs.rediskeys import RediKeys
from src.voice.roster import VoiceRoster
from tests.service_db import run


def test_leave_does_not_delete_a_new_set():
    redis = AsyncMock()
    redis.scard.return_value = 0
    run(VoiceRoster(Mock(redis=redis)).remove("room", "a"))
    redis.srem.assert_awaited_once_with(RediKeys.channel_voice_members("room"), "a")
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
    pipe.delete.assert_called_once_with(key)
