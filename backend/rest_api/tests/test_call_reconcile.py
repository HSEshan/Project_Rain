"""A lost webhook must not leave the call list wrong for good."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from libs.db import Channel, ChannelType, generate_id
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.utils import CurrentUser
from src.demo.data import DEMO_USERNAME
from src.guild.service import GuildService
from src.voice import reconcile
from src.voice import service as voice_service
from src.voice.service import VoiceService
from tests.service_db import run, side_effects, world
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
    monkeypatch.setattr(reconcile, "remove_from_rooms", AsyncMock())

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


def test_someone_whose_leaving_was_lost_is_removed_and_announced(compare, side_effects):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            roster, check = compare(w, {room: {ann.id: ("PA_1", 1)}}, {})
            assert await check == 1
            assert roster.rooms[room] == {}
            assert [e.text for e in voice_events(side_effects)] == ["ann left voice"]

    run(scenario())


def test_someone_whose_joining_was_lost_is_added(compare, side_effects):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            roster, check = compare(w, {}, {room: {ann.id: ("PA_1", 1)}})
            assert await check == 1
            assert ann.id in roster.rooms[room]
            assert len(voice_events(side_effects)) == 1

    run(scenario())


def test_missed_reconnect_replaces_the_old_connection_without_announcing(compare, side_effects):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            roster, check = compare(w, {room: {ann.id: ("PA_1", 1)}}, {room: {ann.id: ("PA_2", 2)}})
            await check
            await roster.apply_change(room, ann.id, joined=False, sid="PA_1", joined_at_ms=1)
            assert roster.rooms[room] == {ann.id: ("PA_2", 2)}
            assert voice_events(side_effects) == []

    run(scenario())


def test_a_roster_that_is_right_is_left_alone(compare, side_effects):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            side_effects.events.clear()
            same = {room: {ann.id: ("PA_1", 1)}}
            _, check = compare(w, same, same)
            assert await check == 0
            assert voice_events(side_effects) == []

    run(scenario())


def test_someone_who_reconnects_during_the_check_stays(compare, side_effects):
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
def test_no_answer_changes_nothing(compare, side_effects, silent):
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


def test_failed_kick_is_retried_then_absence_announced_once(compare, side_effects):
    async def scenario():
        async with world() as w:
            ann, bob = await w.user("ann"), await w.user("bob")
            guild = await w.guild(ann)
            await w.member(guild, bob)
            room = await guild_voice_channel(w, guild)
            await w.call(GuildService, "remove_guild_member", ann, guild, bob.id)
            assert side_effects.removed_from_rooms == [([room], bob.id)]
            # The initial best-effort request left both connections active.
            listed = {room: {ann.id: ("PA_1", 1), bob.id: ("PA_2", 2)}}
            actual = {room: dict(listed[room])}
            _, check = compare(w, listed, actual)
            await check
            reconcile.remove_from_rooms.assert_awaited_once_with([room], bob.id)
            assert not voice_events(side_effects)
            del actual[room][bob.id]
            await reconcile.reconcile_rosters(w.sessions)
            await reconcile.reconcile_rosters(w.sessions)
            assert listed == actual
            assert [e.text for e in voice_events(side_effects)] == ["bob left voice"]

    run(scenario())


def test_all_calls_checked_once_after_livekit(compare, side_effects):
    async def scenario():
        async with world() as w:
            voice, (demo,) = await call_with(w, DEMO_USERNAME)
            bob, cam = await w.user("bob"), await w.user("cam")
            dm = await w.channel(ChannelType.DM, demo, bob)
            group = await w.channel(ChannelType.GROUP_DM, demo, bob, cam)
            same = {room: {demo.id: ("PA_1", 1)} for room in (voice, dm, group)}
            order = []
            event.listen(
                w.engine.sync_engine, "before_cursor_execute", lambda *_: order.append("sql")
            )
            _, check = compare(w, same, same, lambda _: order.append("livekit"))
            await check
            assert order == ["livekit"] * 3 + ["sql"]
            reconcile.remove_from_rooms.assert_not_awaited()

    run(scenario())


@pytest.mark.parametrize("failure", [OSError(), [], [("bad", "row", False)]])
def test_unreliable_memberships_remove_nobody(compare, side_effects, monkeypatch, failure):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            read = AsyncMock(
                side_effect=failure if isinstance(failure, Exception) else None,
                return_value=failure,
            )
            monkeypatch.setattr(AsyncSession, "execute", read)
            same = {room: {ann.id: ("PA_1", 1), generate_id(): ("PA_2", 2)}}
            _, check = compare(w, same, same)
            await check
            read.assert_awaited_once()
            reconcile.remove_from_rooms.assert_not_awaited()

    run(scenario())


def test_someone_added_again_meanwhile_is_left_alone(compare, side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            same = {room: {ann.id: ("PA_1", 1)}}
            _, check = compare(w, same, same)
            # The first answer is from before they were added again
            real, answers = reconcile._non_members, [{(room, ann.id)}]

            async def read(*args):
                return answers.pop() if answers else await real(*args)

            monkeypatch.setattr(reconcile, "_non_members", read)
            await check
            reconcile.remove_from_rooms.assert_not_awaited()

    run(scenario())


def test_who_left_is_taken_off_even_if_memberships_cannot_be_read(
    compare, side_effects, monkeypatch
):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            bob, cam = await w.user("bob"), await w.user("cam")
            listed = {room: {ann.id: ("PA_1", 1), bob.id: ("PA_2", 2)}}
            actual = {room: {ann.id: ("PA_1", 1), cam.id: ("PA_3", 3)}}
            _, check = compare(w, listed, actual)
            monkeypatch.setattr(reconcile, "_non_members", AsyncMock(side_effect=OSError()))
            await check
            # Bob left. Cam may not be a member, so stays off until that is known
            assert listed == {room: {ann.id: ("PA_1", 1)}}
            assert [e.text for e in voice_events(side_effects)] == ["bob left voice"]
            reconcile.remove_from_rooms.assert_not_awaited()

    run(scenario())


def test_deleted_channel_and_missing_member_retry_independently(compare, side_effects):
    async def scenario():
        async with world() as w:
            room, (ann,) = await call_with(w, "ann")
            async with w.session() as db:
                await db.execute(
                    update(Channel).where(Channel.id == room).values(deleted_at=datetime.now(UTC))
                )
                await db.commit()
            other = generate_id()
            actual = {room: {ann.id: ("PA_1", 1), other: ("PA_2", 2), "agent": ("PA_3", 3)}}
            _, check = compare(w, {}, actual)
            reconcile.remove_from_rooms.side_effect = [TimeoutError(), None]
            await check
            assert {c.args[1] for c in reconcile.remove_from_rooms.await_args_list} == {
                ann.id,
                other,
            }
            assert not voice_events(side_effects)

    run(scenario())
