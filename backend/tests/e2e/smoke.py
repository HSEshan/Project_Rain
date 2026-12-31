"""End-to-end smoke test for Project Rain.

Runs against a live `docker compose up` stack (Caddy on :8080). Stdlib only, so
it needs no host virtualenv:

    docker compose up -d
    python backend/tests/e2e/smoke.py

or, with RAIN_STACK=k8s, against the cluster in `k8s/local` (`stack.py`).

It covers the main path (register, friend, DM, guild create,
guild channels, invite accept) plus the websocket round trip (message ->
postgres -> second client), which is driven inside the ws_gateway container.

The checks live in `sections/`, one file per area, and `SECTIONS` below is the order
they run in. Later sections use what earlier ones made (`World` in `harness.py`).

It creates real rows in the dev database; user names are randomised per run.
"""

import sys

from harness import FAILURES, World
from sections import (
    accounts,
    demo,
    direct_messages,
    guild_roles,
    guilds,
    messages,
    profiles,
    realtime,
    uploads,
    voice,
)

SECTIONS = [
    accounts.sign_up,
    accounts.closed_without_a_token,
    accounts.failures_are_explained,
    accounts.refresh_tokens,
    direct_messages.friend_requests,
    direct_messages.membership,
    guilds.create,
    guilds.create_channels,
    guilds.invite,
    guilds.decline_invite,
    guilds.remove_member,
    profiles.card,
    profiles.bio,
    direct_messages.group_dms,
    direct_messages.calls,
    realtime.round_trip,
    realtime.multiple_sockets,
    realtime.bus_loss,
    realtime.worker_crash,
    guild_roles.change_roles,
    guild_roles.update_guild,
    guild_roles.delete_channel,
    guild_roles.voice_roster_of_a_closed_channel,
    guild_roles.own_permissions,
    guild_roles.kick_by_rank,
    guild_roles.delete_guild,
    messages.edit_and_delete,
    messages.history_pages,
    messages.change_feed,
    messages.read_states,
    guilds.leave_and_transfer,
    guilds.invite_links,
    guilds.bans,
    demo.reset_after_an_owner,
    realtime.hostile_client,
    realtime.sequence_numbers,
    realtime.events_from_rest,
    uploads.uploads,
    demo.reset_the_rest,
    voice.sfu,
]


def main() -> int:
    world = World()
    for section in SECTIONS:
        section(world)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S):")
        for failure in FAILURES:
            print(" -", failure)
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
