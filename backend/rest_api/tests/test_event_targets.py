"""Each builder addresses the right kind of thing.

A channel id sent as a user id is a valid event that reaches nobody.
"""

import inspect
from uuid import uuid4

import pytest
from src.realtime import events

TO_A_CHANNEL = {"message_edited", "message_deleted", "voice_state_changed"}
BUILDERS = {
    name: build
    for name, build in inspect.getmembers(events, inspect.isfunction)
    if build.__module__ == events.__name__
}


@pytest.mark.parametrize("name", BUILDERS)
def test_target(name):
    build = BUILDERS[name]
    args = {parameter: str(uuid4()) for parameter in inspect.signature(build).parameters}
    event = build(**args)
    if name in TO_A_CHANNEL:
        assert event.channel_id == args["channel_id"]
    else:
        assert event.user_id == args.get("to_user_id", args.get("user_id"))


def test_the_channel_builders_exist():
    assert TO_A_CHANNEL < BUILDERS.keys()
