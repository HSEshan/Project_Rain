"""What arrives over the websocket, and what survives a part of the system failing."""

import json
import subprocess
import uuid

import stack
from harness import E2E, call, check, insert_messages, one_message, psql, register, run_probe


def round_trip(w):
    print("== websocket round trip ==")
    # Someone with a row in every list, so that `READY` has something to get wrong
    listed, l_friend, l_asker, l_asked = (
        register(f"li_{n}") for n in ("me", "friend", "asker", "asked")
    )
    for sender, to in ((l_friend, listed), (l_asker, listed), (listed, l_asked)):
        call(
            "POST",
            f"/friendship/friends/request?to_username={to['username']}",
            token=sender["token"],
        )
    _, waiting = call("GET", "/friendship/friends/request/me", token=listed["token"])
    from_friend = next(r["id"] for r in waiting if r["from_user_id"] == l_friend["id"])
    call("POST", f"/friendship/friends/request/{from_friend}/accept", token=listed["token"])
    call("POST", "/guilds/", {"name": "Mine", "description": ""}, token=listed["token"])
    _, theirs = call(
        "POST", "/guilds/", {"name": "Theirs", "description": ""}, token=l_asker["token"]
    )
    call(
        "POST", f"/guilds/{theirs['id']}/invite", {"user_id": listed["id"]}, token=l_asker["token"]
    )
    run_probe(
        "ws_probe.py",
        {
            "sender": w.alice,
            "receiver": w.bob,
            "listed": listed,
            "channel_id": w.dm_channel_id,
            "text": f"smoke test {uuid.uuid4().hex[:6]}",
        },
        "websocket round trip",
    )


def multiple_sockets(w):
    print("== one user, multiple sockets ==")
    run_probe(
        "multi_socket_probe.py",
        {
            "sender": w.alice,
            "receiver": w.bob,
            "channel_id": w.dm_channel_id,
            "text": f"multi socket {uuid.uuid4().hex[:6]}",
        },
        "multi socket probe",
    )


def bus_loss(w):
    print("== losing the event bus ==")
    run_probe(
        "bus_loss_probe.py",
        {"sender": w.alice, "receiver": w.bob, "channel_id": w.dm_channel_id},
        "bus loss probe",
    )


def worker_crash(w):
    print("== the worker crashes ==")
    # Nothing arrives live without it, and nothing may be lost: what was sent
    # meanwhile is delivered, in order, when it is back
    worker_probe = subprocess.Popen(
        stack.exec_in(
            "ws_gateway",
            "python",
            "-c",
            stack.script((E2E / "worker_loss_probe.py").read_text(encoding="utf-8")),
            json.dumps({"channel_id": w.dm_channel_id, "sender": w.alice, "receiver": w.bob}),
        ),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        for expected, act in (("connected", stack.crash_worker), ("sent", stack.start_worker)):
            check(
                f"the probe got as far as: {expected}",
                worker_probe.stdout.readline().strip() == expected,
            )
            act()
            worker_probe.stdin.write("go\n")
            worker_probe.stdin.flush()
        print(worker_probe.communicate(timeout=60)[0].rstrip())
        check("worker crash probe", worker_probe.returncode == 0)
        check("the worker came back up", stack.worker_running(), "see the worker's log")
    finally:
        worker_probe.kill()
        stack.start_worker()


def hostile_client(w):
    print("== a hostile websocket client ==")
    # Fresh users: bob and alice share a DM that mallory has no part in
    w.ws_alice, ws_bob, ws_mallory = register("wa_alice"), register("wa_bob"), register("wa_mal")
    call(
        "POST",
        f"/friendship/friends/request?to_username={ws_bob['username']}",
        token=w.ws_alice["token"],
    )
    _, ws_requests = call("GET", "/friendship/friends/request/me", token=ws_bob["token"])
    _, w.ws_friendship = call(
        "POST",
        f"/friendship/friends/request/{ws_requests[0]['id']}/accept",
        token=ws_bob["token"],
    )
    # The probe's duplicate-key attempt needs a row to collide with
    insert_messages(w.ws_friendship["dm_channel_id"], w.ws_alice["id"], one_message("seed"))
    run_probe(
        "ws_abuse_probe.py",
        {
            "alice": w.ws_alice,
            "bob": ws_bob,
            "mallory": ws_mallory,
            "channel_id": w.ws_friendship["dm_channel_id"],
            "max_message_length": 4000,
        },
        "websocket abuse probe",
    )


def sequence_numbers(w):
    print("== message sequence numbers ==")
    run_probe(
        "seq_probe.py",
        {"channel_id": w.ws_friendship["dm_channel_id"], "sender_id": w.ws_alice["id"]},
        "sequence number probe",
    )
    # Everything above wrote messages through the socket, the demo seeder or the
    # SQL fixture helper, and edited and deleted some over REST. No counter may sit
    # below a number already used, or the next writer would collide. (That every
    # row has its numbers is the columns' NOT NULL, not a check here.)
    check(
        "no channel's counter is below a number it has handed out",
        psql(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM channels c WHERE c.last_seq < "
            "(SELECT coalesce(max(greatest(seq, change_seq)), 0) FROM messages "
            "WHERE channel_id = c.id)) "
            "THEN RAISE EXCEPTION 'counter behind'; END IF; END $$"
        ),
    )


def events_from_rest(w):
    print("== realtime events from rest mutations ==")
    # Fresh users: this probe drives its own friend request and guild join
    run_probe(
        "realtime_probe.py",
        {
            "alice": register("rt_alice"),
            "bob": register("rt_bob"),
            "carol": register("rt_carol"),
            "dave": register("rt_dave"),
        },
        "realtime probe",
    )
