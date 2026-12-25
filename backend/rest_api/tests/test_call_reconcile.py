"""A lost webhook must not leave the call list wrong for good."""

import pytest
from fastapi import HTTPException
from src.auth.utils import CurrentUser
from src.voice import reconcile
from src.voice import service as voice_service
from src.voice.service import VoiceService
from tests.service_db import run, side_effects, world  # noqa: F401
from tests.test_friendship_and_voice import guild_voice_channel, voice_events


class Roster:
    """Members with their connection, and the rule that a newer one wins."""

    def __init__(self, rooms):
        self.rooms = rooms

    async def sessions(self):
        return None if self.rooms is None else {r: dict(m) for r, m in self.rooms.items()}

    async def members(self, room):
        return None if self.rooms is None else sorted(self.rooms.get(room, {}))

    async def apply_change(self, room, user_id, *, joined, sid=None, joined_at_ms=0):
        held = self.rooms.setdefault(room, {})
        if joined:
            held[user_id] = (sid, joined_at_ms)
            return True
        if held.get(user_id, (sid,))[0] != sid:
            return False
        held.pop(user_id, None)
        return True


@pytest.fixture()
def compare(monkeypatch):
    def with_state(w, listed, actual, meanwhile=None):
        roster = Roster(listed)
        monkeypatch.setattr(reconcile, "voice_roster", roster)
        monkeypatch.setattr(voice_service, "voice_roster", roster)
        monkeypatch.setattr(reconcile.settings, "LIVEKIT_API_SECRET", "x" * 32)

        async def rooms():
            return None if actual is None else set(actual)

        async def participants(room):
            if meanwhile:
                meanwhile(roster)
            return actual.get(room)

        monkeypatch.setattr(reconcile, "list_rooms", rooms)
        monkeypatch.setattr(reconcile, "list_participants", participants)
        return roster, reconcile.reconcile_rosters(w.sessions)

    return with_state


async def call_with(w, *names):
    people = [await w.user(name) for name in names]
    guild = await w.guild(people[0], *people[1:])
    return await guild_voice_channel(w, guild), people


def test_someone_whose_leaving_was_lost_is_removed_and_announced(compare, side_effects):  # noqa: F811
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            roster, check = compare(w, {room: {ann.id: ("PA_1", 1)}}, {})
            assert await check == 1
            assert roster.rooms[room] == {}
            assert [e.text for e in voice_events(side_effects)] == ["ann left voice"]

    run(scenario())


def test_someone_whose_joining_was_lost_is_added(compare, side_effects):  # noqa: F811
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            roster, check = compare(w, {}, {room: {ann.id: ("PA_1", 1)}})
            assert await check == 1
            assert ann.id in roster.rooms[room]
            assert len(voice_events(side_effects)) == 1

    run(scenario())


def test_a_roster_that_is_right_is_left_alone(compare, side_effects):  # noqa: F811
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            same = {room: {ann.id: ("PA_1", 1)}}
            _, check = compare(w, same, same)
            assert await check == 0
            assert voice_events(side_effects) == []

    run(scenario())


def test_someone_who_reconnects_during_the_check_stays(compare, side_effects):  # noqa: F811
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()

            def back_again(roster):
                roster.rooms[room][ann.id] = ("PA_2", 2)

            roster, check = compare(
                w, {room: {ann.id: ("PA_1", 1)}}, {room: {}}, meanwhile=back_again
            )
            await check
            assert roster.rooms[room] == {ann.id: ("PA_2", 2)}
            assert voice_events(side_effects) == []

    run(scenario())


@pytest.mark.parametrize("silent", ["livekit", "redis", "room"])
def test_no_answer_changes_nothing(compare, side_effects, silent):  # noqa: F811
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            listed = None if silent == "redis" else {room: {ann.id: ("PA_1", 1)}}
            actual = {"livekit": None, "redis": {}, "room": {room: None}}[silent]
            _, check = compare(w, listed, actual)
            assert await check == 0
            assert voice_events(side_effects) == []

    run(scenario())


def test_an_unreadable_roster_is_not_an_empty_call(compare):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            compare(w, None, {})[1].close()
            me = CurrentUser(id=ann.id, email="a@example.test", name="ann")
            with pytest.raises(HTTPException) as refused:
                await w.call(VoiceService, "participants", me, room)
            assert refused.value.status_code == 503

    run(scenario())
