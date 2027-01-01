"""Friend requests (the gate in front of every DM) and who may get a voice token.

A friend request is only the recipient's to answer, and accepting one is what
creates the DM. A voice token is only for a member of a callable channel: the
token is the whole of the SFU's authorization, so `join` is the check.
"""

import asyncio

import jwt
import pytest
from libs.db import ChannelMember, ChannelType, FriendRequest, Friendship
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from src.channel.repository import ChannelRepository
from src.core.config import settings
from src.friendship.repository import FriendshipRepository
from src.friendship.service import FriendshipService
from src.utils.exceptions import (
    AlreadyExistsException,
    ForbiddenException,
    NotFoundException,
)
from src.voice import service as voice_service
from src.voice.service import VoiceService
from tests.service_db import run, side_effects, world


async def requested(w, sender, recipient):
    return await w.call(FriendshipService, "create_friend_request", sender, recipient.name)


def test_only_the_recipient_answers_a_friend_request(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            request = await requested(w, a, b)
            for someone in (a, c):
                # The same words as for a request that does not exist
                with pytest.raises(NotFoundException, match="Friend request not found"):
                    await w.call(FriendshipService, "accept_friend_request", someone, request.id)
                with pytest.raises(NotFoundException, match="Friend request not found"):
                    await w.call(FriendshipService, "reject_friend_request", someone.id, request.id)
            assert await w.scalars(select(Friendship.user_1_id)) == []

    run(scenario())


def test_accepting_makes_friends_and_a_two_person_dm(side_effects):
    async def scenario():
        async with world() as w:
            a, b = await w.user("a"), await w.user("b")
            request = await requested(w, a, b)
            accepted = await w.call(FriendshipService, "accept_friend_request", b, request.id)
            assert accepted.friend_id == a.id
            members = await w.scalars(
                select(ChannelMember.user_id).where(
                    ChannelMember.channel_id == accepted.dm_channel_id
                )
            )
            assert {str(m) for m in members} == {a.id, b.id}
            assert await w.scalars(select(FriendRequest.id)) == []
            # A second request either way is refused now
            with pytest.raises(AlreadyExistsException):
                await requested(w, b, a)

    run(scenario())


def test_requests_cannot_be_duplicated_or_sent_to_yourself(side_effects):
    async def scenario():
        async with world() as w:
            a, b = await w.user("a"), await w.user("b")
            await requested(w, a, b)
            with pytest.raises(AlreadyExistsException):
                await requested(w, a, b)
            with pytest.raises(AlreadyExistsException):
                await requested(w, b, a)
            with pytest.raises(AlreadyExistsException):
                await requested(w, a, a)

    run(scenario())


# --------------------------------------------------------------------------
# Voice tokens
# --------------------------------------------------------------------------


class EmptyRoster:
    async def members(self, room):
        return []


@pytest.fixture()
def voice(monkeypatch):
    monkeypatch.setattr(voice_service, "voice_roster", EmptyRoster())
    monkeypatch.setattr(settings, "LIVEKIT_API_SECRET", "test-secret-for-tokens")
    monkeypatch.setattr(settings, "LIVEKIT_API_KEY", "test-key")


def test_a_voice_token_is_for_members_only(side_effects, voice):
    async def scenario():
        async with world() as w:
            owner, out = await w.user("owner"), await w.user("out")
            guild_id = await w.guild(owner)
            voice_channel = next(
                str(c.id)
                for c in await w.guild_channels(guild_id)
                if c.type == ChannelType.GUILD_VOICE
            )
            with pytest.raises(NotFoundException):
                await w.call(VoiceService, "join", out, voice_channel)
            with pytest.raises(NotFoundException):
                await w.call(VoiceService, "participants", out, voice_channel)

            joined = await w.call(VoiceService, "join", owner, voice_channel)
            claims = jwt.decode(
                joined.token,
                "test-secret-for-tokens",
                algorithms=["HS256"],
                options={"verify_aud": False},
            )
            # The token names this room and this person, nothing wider
            assert claims["video"]["room"] == voice_channel
            assert claims["sub"] == owner.id

    run(scenario())


def test_a_guild_text_channel_cannot_be_called(side_effects, voice):
    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            guild_id = await w.guild(owner)
            text = next(
                str(c.id)
                for c in await w.guild_channels(guild_id)
                if c.type == ChannelType.GUILD_TEXT
            )
            with pytest.raises(ForbiddenException):
                await w.call(VoiceService, "join", owner, text)

    run(scenario())


@pytest.mark.parametrize("kind", [ChannelType.DM, ChannelType.GROUP_DM])
def test_direct_conversations_can_be_called_by_their_members(side_effects, voice, kind):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]
            channel = await w.channel(kind, a, b)
            assert (await w.call(VoiceService, "join", b, channel)).room == channel
            with pytest.raises(NotFoundException):
                await w.call(VoiceService, "join", c, channel)

    run(scenario())


# --------------------------------------------------------------------------
# Voice joins reported by LiveKit
# --------------------------------------------------------------------------


class RecordingRoster:
    def __init__(self):
        self.rooms: dict[str, set[str]] = {}

    async def apply_change(self, room, user_id, *, joined, **kwargs):
        if joined:
            self.rooms.setdefault(room, set()).add(user_id)
        else:
            self.rooms.get(room, set()).discard(user_id)
        return True

    async def members(self, room):
        return sorted(self.rooms.get(room, set()))


@pytest.fixture()
def livekit(monkeypatch, side_effects):
    """The roster, and LiveKit's RemoveParticipant, recorded."""
    roster = RecordingRoster()
    monkeypatch.setattr(voice_service, "voice_roster", roster)
    monkeypatch.setattr(voice_service, "remove_from_rooms", side_effects.remove_from_rooms)
    return roster


def voice_events(side_effects):
    return [e for e in side_effects.events if e.event_type.name == "VOICE_STATE"]


async def guild_voice_channel(w, guild_id):
    return next(
        str(c.id) for c in await w.guild_channels(guild_id) if c.type == ChannelType.GUILD_VOICE
    )


def test_voice_roster_hidden_if_channel_deleted_after_membership_check(monkeypatch, voice):
    check = ChannelRepository.check_channel_member

    async def delete_after_check(db, user_id, channel_id):
        member = await check(db, user_id, channel_id)
        # Simulate a deletion becoming visible before the next SELECT.
        await ChannelRepository.delete_channels(db, [channel_id])
        return member

    monkeypatch.setattr(ChannelRepository, "check_channel_member", delete_after_check)

    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))
            with pytest.raises(NotFoundException):
                await w.call(VoiceService, "participants", owner, room)

    run(scenario())


def test_a_member_joining_voice_is_rostered_and_announced(side_effects, livekit):
    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))

            await w.call(
                VoiceService, "handle_participant_change", room=room, user_id=owner.id, joined=True
            )

            assert await livekit.members(room) == [owner.id]
            assert side_effects.removed_from_rooms == []
            assert len(voice_events(side_effects)) == 1

    run(scenario())


def test_a_removed_member_rejoining_with_an_old_token_is_removed_again(side_effects, livekit):
    """Kicked, then back in the room with the token they held."""

    async def scenario():
        async with world() as w:
            owner, mallory = await w.user("owner"), await w.user("mallory")
            guild_id = await w.guild(owner)
            room = await guild_voice_channel(w, guild_id)
            # Not a member of the guild, so not of its voice channel: the state a
            # kick or a ban leaves behind
            await w.call(
                VoiceService,
                "handle_participant_change",
                room=room,
                user_id=mallory.id,
                joined=True,
            )

            assert side_effects.removed_from_rooms == [([room], mallory.id)]
            assert await livekit.members(room) == []
            assert voice_events(side_effects) == []

    run(scenario())


def test_someone_who_left_a_group_dm_cannot_rejoin_its_call(side_effects, livekit):
    async def scenario():
        async with world() as w:
            a, b, gone = [await w.user(n) for n in ("a", "b", "gone")]
            room = await w.channel(ChannelType.GROUP_DM, a, b)

            await w.call(
                VoiceService, "handle_participant_change", room=room, user_id=gone.id, joined=True
            )

            assert side_effects.removed_from_rooms == [([room], gone.id)]
            assert await livekit.members(room) == []

    run(scenario())


def test_leaving_needs_no_membership(side_effects, livekit):
    """A leave is always honoured: it can only shrink the roster."""

    async def scenario():
        async with world() as w:
            owner, stranger = await w.user("owner"), await w.user("stranger")
            room = await guild_voice_channel(w, await w.guild(owner))
            await livekit.apply_change(room, stranger.id, joined=True)

            await w.call(
                VoiceService,
                "handle_participant_change",
                room=room,
                user_id=stranger.id,
                joined=False,
            )

            assert await livekit.members(room) == []
            assert side_effects.removed_from_rooms == []

    run(scenario())


# --------------------------------------------------------------------------
# The membership check on a join, when the database blips
# --------------------------------------------------------------------------


def flaky_membership(monkeypatch, failures):
    """`_is_member` that raises a connection error `failures` times first."""
    from sqlalchemy.exc import OperationalError

    real = VoiceService._is_member
    calls = {"n": 0}

    async def is_member(self, channel_id, user_id):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise OperationalError("SELECT", {}, ConnectionError("connection reset"))
        return await real(self, channel_id, user_id)

    monkeypatch.setattr(VoiceService, "_is_member", is_member)
    monkeypatch.setattr(voice_service, "MEMBERSHIP_RETRY_DELAY_SECONDS", 0)
    return calls


def test_a_transient_db_error_on_join_is_retried(side_effects, livekit, monkeypatch):
    calls = flaky_membership(monkeypatch, failures=1)

    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))

            await w.call(
                VoiceService, "handle_participant_change", room=room, user_id=owner.id, joined=True
            )

            assert calls["n"] == 2
            assert await livekit.members(room) == [owner.id]
            assert side_effects.removed_from_rooms == []
            assert len(voice_events(side_effects)) == 1

    run(scenario())


def test_a_persistent_db_error_on_join_fails_closed(side_effects, livekit, monkeypatch):
    from structlog.testing import capture_logs

    calls = flaky_membership(monkeypatch, failures=99)

    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))

            with capture_logs() as logs:
                await w.call(
                    VoiceService,
                    "handle_participant_change",
                    room=room,
                    user_id=owner.id,
                    joined=True,
                )

            assert calls["n"] == 2
            # Unverified, so not on the roster and not announced; but not thrown
            # out of the room either, since they may well be a member
            assert await livekit.members(room) == []
            assert voice_events(side_effects) == []
            assert side_effects.removed_from_rooms == []

            errors = [e for e in logs if e["log_level"] == "error"]
            assert len(errors) == 1
            assert errors[0]["room"] == room and errors[0]["user_id"] == owner.id
            # Ids only: nothing else about the user goes in the log
            assert all("example.test" not in str(e) for e in logs)

    run(scenario())


def test_a_failed_username_lookup_still_announces_the_join(side_effects, livekit, monkeypatch):
    """The roster changes before the username is read; a DB error there must
    not leave the user rostered with no VOICE_STATE for anyone else."""
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import AsyncSession

    real_execute = AsyncSession.execute
    lookups = {"n": 0}

    async def execute(self, statement, *args, **kwargs):
        # Only `SELECT users.username, users.id FROM users ...`; the membership check
        # still works
        if str(statement).startswith("SELECT users.username"):
            lookups["n"] += 1
            raise OperationalError("SELECT", {}, ConnectionError("connection reset"))
        return await real_execute(self, statement, *args, **kwargs)

    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))
            monkeypatch.setattr(AsyncSession, "execute", execute)

            await w.call(
                VoiceService, "handle_participant_change", room=room, user_id=owner.id, joined=True
            )

            assert await livekit.members(room) == [owner.id]
            events = voice_events(side_effects)
            assert len(events) == 1
            assert events[0].metadata["user_id"] == owner.id
            assert events[0].metadata["username"] == "Someone"
            assert lookups["n"] == 1

    run(scenario())


def test_a_call_change_the_database_refuses_is_still_announced(side_effects, livekit, monkeypatch):
    from libs.db import outbox
    from sqlalchemy.exc import OperationalError

    async def refuse(db, *events):
        raise OperationalError("INSERT", {}, ConnectionError("connection reset"))

    monkeypatch.setattr(outbox, "add", refuse)

    async def scenario():
        async with world() as w:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))
            side_effects.events.clear()
            await w.call(
                VoiceService, "handle_participant_change", room=room, user_id=owner.id, joined=True
            )
            assert len(voice_events(side_effects)) == 1

    run(scenario())


def test_a_non_member_is_not_rostered_after_a_retry(side_effects, livekit, monkeypatch):
    flaky_membership(monkeypatch, failures=1)

    async def scenario():
        async with world() as w:
            owner, mallory = await w.user("owner"), await w.user("mallory")
            room = await guild_voice_channel(w, await w.guild(owner))

            await w.call(
                VoiceService,
                "handle_participant_change",
                room=room,
                user_id=mallory.id,
                joined=True,
            )

            assert await livekit.members(room) == []
            assert voice_events(side_effects) == []
            assert side_effects.removed_from_rooms == [([room], mallory.id)]

    run(scenario())


def test_answering_a_friend_request_locks_it():
    """Declined while being accepted, it must not make a friendship anyway."""
    statements = []

    class Nothing:
        def scalar_one_or_none(self):
            return None

    class Session:
        async def execute(self, statement):
            statements.append(str(statement.compile(dialect=postgresql.dialect())))
            return Nothing()

    async def scenario():
        for answer in ("accept_friend_request", "reject_friend_request"):
            with pytest.raises(NotFoundException):
                await getattr(FriendshipRepository, answer)(Session(), "u", "r")

    asyncio.run(scenario())
    assert len(statements) == 2
    assert all("FOR UPDATE" in s for s in statements)


@pytest.mark.parametrize("handler", ["handle_room_started", "handle_room_finished"])
def test_room_cleanup_batches_names(handler, side_effects, livekit, monkeypatch):
    from unittest.mock import AsyncMock

    async def scenario():
        async with world() as w:
            a, b = [await w.user(n) for n in ("alice", "bob")]
            room = await w.channel(ChannelType.DM, a, b)
            clear = AsyncMock(side_effect=[[], [a.id, b.id]])
            monkeypatch.setattr(livekit, "clear", clear, raising=False)
            async with w.session() as db:
                # The outbox insert aside, the names are one query for everyone
                execute, lookups = db.execute, []

                async def count(statement, *args, **kwargs):
                    if statement.is_select:
                        lookups.append(statement)
                    return await execute(statement, *args, **kwargs)

                monkeypatch.setattr(db, "execute", count)
                cleanup = getattr(VoiceService(db), handler)
                await cleanup(room=room)
                assert len(lookups) == 0
                await cleanup(room=room)
                assert len(lookups) == 1
                assert [e.text for e in voice_events(side_effects)] == [
                    "alice left voice",
                    "bob left voice",
                ]

    run(scenario())


@pytest.mark.parametrize(
    "departure", ["participant_left", "participant_connection_aborted", "replayed_join"]
)
def test_old_connection_cannot_remove_replacement(departure, side_effects, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from src.voice.roster import VoiceRoster
    from src.voice.routes import _handle

    async def scenario():
        async with world() as w, w.session() as db:
            owner = await w.user("owner")
            room = await guild_voice_channel(w, await w.guild(owner))
            members, sessions = set(), {}
            redis = Mock()
            pipe = redis.pipeline.return_value
            pipe.sadd.side_effect = lambda key, user: members.add(user)
            pipe.srem.side_effect = lambda key, user: members.discard(user)
            pipe.hset.side_effect = lambda key, user, sid: sessions.update({user: sid.encode()})
            pipe.hget = AsyncMock(side_effect=lambda key, user: sessions.get(user))
            pipe.hdel.side_effect = lambda key, user: sessions.pop(user, None)
            pipe.execute = AsyncMock()

            async def transaction(callback, *keys, **kwargs):
                return await callback(pipe)

            redis.transaction = transaction
            monkeypatch.setattr(voice_service, "voice_roster", VoiceRoster(Mock(redis=redis)))

            async def webhook(event, sid):
                await _handle(
                    payload={
                        "event": event,
                        "room": {"name": room},
                        "participant": {
                            "identity": owner.id,
                            "sid": sid,
                            "joinedAtMs": "1000" if sid == "PA_old" else "1001",
                        },
                    },
                    voice_service=VoiceService(db),
                )

            if departure != "participant_connection_aborted":
                await webhook("participant_joined", "PA_old")
            await webhook("participant_joined", "PA_new")
            before = len(voice_events(side_effects))
            if departure == "replayed_join":
                await webhook("participant_joined", "PA_old")
            else:
                await webhook(departure, "PA_old")
            assert members == {owner.id}
            assert len(voice_events(side_effects)) == before
            # A repeated delivery of the current join is announced again
            await webhook("participant_joined", "PA_new")
            assert len(voice_events(side_effects)) == before + 1
            await webhook("participant_left", "PA_new")
            assert not members and sessions[owner.id] == b"1001:!PA_new"
            assert len(voice_events(side_effects)) == before + 2
            # Start a fresh room. A newer connection whose join was lost can still leave
            sessions.clear()
            await webhook("participant_joined", "PA_old")
            await webhook("participant_left", "PA_new")
            assert not members and sessions[owner.id] == b"1001:!PA_new"

    run(scenario())


def test_profile_never_loses_the_relationship_during_acceptance(side_effects, monkeypatch):
    from src.user.schemas import FriendState
    from src.user.service import UserService

    async def scenario():
        async with world() as w:
            a, b = [await w.user(n) for n in ("alice", "bob")]
            request = await requested(w, a, b)
            async with w.session() as db:
                execute = db.execute

                async def accept_after_read(statement, *args, **kwargs):
                    result = await execute(statement, *args, **kwargs)
                    monkeypatch.setattr(db, "execute", execute)
                    await w.call(FriendshipService, "accept_friend_request", b, request.id)
                    return result

                monkeypatch.setattr(db, "execute", accept_after_read)
                state = await UserService(db)._friend_state(a.id, b.id)
                assert state in (FriendState.REQUEST_SENT, FriendState.FRIENDS)

    run(scenario())
