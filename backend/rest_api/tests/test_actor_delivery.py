"""Phase 26 B1: whoever makes a change hears about it too.

The tab that made a change applies the REST response itself; the actor's other
tabs only learn of it from an event. These pin that every mutation which used
to leave the actor out now reaches them, with an action that reads right from
their side (never "X accepted your request" sent to X).
"""

from libs.event.schema import EventAction
from src.channel.schemas import GroupDMCreate, GroupDMMemberAdd, GroupDMUpdate
from src.channel.service import ChannelService
from src.friendship.service import FriendshipService
from tests.service_db import run, side_effects, world  # noqa: F401


def actions_for(recorder, user) -> list[str]:
    return [
        (e.metadata or {}).get("action")
        for e in recorder.events
        if str(e.target_id or e.receiver_id) == str(user.id)
    ]


def test_friend_requests_reach_both_ends_whatever_happens(side_effects):
    async def scenario():
        async with world() as w:
            a, b, c = [await w.user(n) for n in "abc"]

            to_b = await w.call(FriendshipService, "create_friend_request", a, b.name)
            assert actions_for(side_effects, a) == [EventAction.FRIENDS_CHANGED.value]
            assert actions_for(side_effects, b) == [EventAction.FRIEND_REQUEST_RECEIVED.value]

            side_effects.events.clear()
            await w.call(FriendshipService, "accept_friend_request", b, to_b.id)
            assert actions_for(side_effects, a) == [EventAction.FRIEND_REQUEST_ACCEPTED.value]
            assert sorted(actions_for(side_effects, b)) == sorted(
                [EventAction.CHANNELS_CHANGED.value, EventAction.FRIENDS_CHANGED.value]
            )

            to_c = await w.call(FriendshipService, "create_friend_request", a, c.name)
            side_effects.events.clear()
            await w.call(FriendshipService, "reject_friend_request", c.id, to_c.id)
            assert actions_for(side_effects, c) == [EventAction.FRIENDS_CHANGED.value]
            assert actions_for(side_effects, a) == [EventAction.FRIENDS_CHANGED.value]

    run(scenario())


def test_group_dm_changes_reach_the_actor(side_effects):
    async def scenario():
        async with world() as w:
            me = await w.user("me")
            f1, f2, f3 = [await w.user(n) for n in ("f1", "f2", "f3")]
            for friend in (f1, f2, f3):
                await w.friends(me, friend)

            group = await w.call(
                ChannelService, "create_group_dm", me, GroupDMCreate(user_ids=[f1.id, f2.id])
            )
            for person in (me, f1, f2):
                assert actions_for(side_effects, person) == [EventAction.CHANNELS_CHANGED.value]

            side_effects.events.clear()
            await w.call(ChannelService, "update_group_dm", me, group.id, GroupDMUpdate(name="Crew"))
            for person in (me, f1, f2):
                assert actions_for(side_effects, person) == [EventAction.GROUP_DM_UPDATED.value]

            side_effects.events.clear()
            await w.call(
                ChannelService, "add_group_dm_member", me, group.id, GroupDMMemberAdd(user_id=f3.id)
            )
            assert actions_for(side_effects, me) == [EventAction.GROUP_DM_UPDATED.value]
            # The newcomer's membership changed; a roster update would undersell it
            assert actions_for(side_effects, f3) == [EventAction.CHANNELS_CHANGED.value]

    run(scenario())
