"""Websocket half of the end-to-end smoke test.

Runs *inside* the ws_gateway container (it needs the `websockets` package and
the compose network), driven by `smoke.py`. Takes the fixture JSON as argv[1].
"""

import asyncio
import json
import sys
import urllib.request

import websockets

ctx = json.loads(sys.argv[1])
GATEWAY = "ws://ws_gateway:8000/"
# The dev edge, where the browser loads the app from (CORS_ALLOWED_ORIGINS)
ORIGIN = "http://localhost:8080"
CHANNEL = ctx["channel_id"]
TEXT = ctx["text"]


def connect(user: dict, origin: str | None = ORIGIN):
    """As a browser does: the access cookie goes with the upgrade, not the URL."""
    return websockets.connect(
        GATEWAY,
        origin=origin,
        additional_headers={"Cookie": f"rain_access={user['token']}"},
    )


async def refused(origin: str | None) -> bool:
    try:
        async with connect(ctx["receiver"], origin):
            return False
    except websockets.InvalidStatus as e:
        return e.response.status_code == 403


def rest(user: dict, path: str, body=None):
    request = urllib.request.Request(
        f"http://rest_api:8000{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {user['token']}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


async def ready_matches_rest(user: dict) -> bool:
    """The first frame must say exactly what the REST routes it replaces say."""
    async with connect(user) as socket:
        ready = json.loads(await asyncio.wait_for(socket.recv(), timeout=10))
    report("READY is the first frame", ready["event_type"] == "ready", ready)
    snapshot = ready.get("snapshot") or {}

    def by(key, rows):
        return sorted(rows or [], key=lambda row: row[key])

    channels = rest(user, "/channels/me")
    direct = [c["id"] for c in channels if c["type"] in ("dm", "group_dm")]
    callable_ids = [c["id"] for c in channels if c["type"] != "guild_text"]
    checks = {
        "channels": by("id", snapshot.get("channels")) == by("id", channels),
        "read states": by("channel_id", snapshot.get("read_states"))
        == by("channel_id", rest(user, "/channels/me/read-states")),
        "DM participants": {
            k: sorted(v) for k, v in snapshot.get("participants", {}).items()
        }
        == {
            k: sorted(v)
            for k, v in rest(user, "/channels/bulk/participants", direct).items()
        },
        "a roster for every channel with calls": sorted(
            snapshot.get("voice_rosters", {})
        )
        == sorted(callable_ids),
        **{
            name: bool(answer := rest(user, path))
            and snapshot.get("lists", {}).get(name) == answer
            for name, path in {
                "friends": "/friendship/friends/me",
                "incoming_requests": "/friendship/friends/request/me",
                "outgoing_requests": "/friendship/friends/request/outgoing",
                "guilds": "/guilds/me",
                "guild_invites": "/guilds/invites/me",
            }.items()
        },
    }
    for name, ok in checks.items():
        report(f"READY matches rest_api: {name}", ok and bool(channels), snapshot)
    return ready["event_type"] == "ready" and bool(channels) and all(checks.values())


async def resume_matches_rest(user: dict, other: dict) -> bool:
    """A resumed channel must get exactly what `/changes` says, and only its
    members may ask."""
    mine = [c["id"] for c in rest(user, "/channels/me")]
    not_mine = [c["id"] for c in rest(other, "/channels/me") if c["id"] not in mine]
    url = f"/channels/{CHANNEL}/changes?limit=200&after="
    head = rest(user, url + "0")["cursor"]

    async def resumed(cursors: dict) -> dict:
        async with connect(user) as socket:
            await socket.send(json.dumps({"event_type": "resume", "cursors": cursors}))
            async with asyncio.timeout(10):
                while True:
                    frame = json.loads(await socket.recv())
                    if frame["event_type"] == "resumed":
                        return frame["channels"]

    ok = True
    for name, after in {
        "one change behind": head - 1,
        "up to date": head,
        "ahead of the channel": head + 5,
    }.items():
        feeds = await resumed({CHANNEL: after, **dict.fromkeys(not_mine, 0)})
        same = feeds == {CHANNEL: rest(user, f"{url}{after}")}
        report(f"resume matches rest_api: {name}", same, feeds)
        ok = ok and same
    report("the resume asked for someone else's channel too", bool(not_mine))
    return ok and bool(not_mine)


async def main() -> int:
    hijack_refused = await refused("https://evil.example") and await refused(None)
    report("the cookie opens no socket for another site's page", hijack_refused)

    url_token_refused = False
    try:
        url = f"{GATEWAY}?token={ctx['receiver']['token']}"
        async with websockets.connect(url, origin=ORIGIN):
            pass
    except websockets.InvalidStatus as e:
        url_token_refused = e.response.status_code == 403
    report("a token in the URL opens nothing", url_token_refused)

    snapshot_matches = await ready_matches_rest(ctx["listed"])

    async with connect(ctx["receiver"]) as receiver:
        async with connect(ctx["sender"]) as sender:
            # both sockets must be registered in redis before the send
            await asyncio.sleep(1)
            await sender.send(
                json.dumps(
                    {"event_type": "message", "target_id": CHANNEL, "text": TEXT}
                )
            )
            try:
                async with asyncio.timeout(10):
                    while True:
                        raw = await receiver.recv()
                        if json.loads(raw)["event_type"] == "message":
                            break
            except asyncio.TimeoutError:
                print("  FAIL  second client received the message (timed out)")
                return 1

    event = json.loads(raw)
    delivered = event.get("text") == TEXT and event.get("target_id") == CHANNEL
    report("second client received the message", delivered, event)

    await asyncio.sleep(1)  # the gateway persists in batches
    req = urllib.request.Request(
        f"http://rest_api:8000/channels/{CHANNEL}/messages?limit=100",
        headers={"Authorization": f"Bearer {ctx['receiver']['token']}"},
    )
    with urllib.request.urlopen(req) as resp:
        history = json.loads(resp.read().decode())["messages"]

    persisted = [m for m in history if m["content"] == TEXT]
    report("message persisted to postgres", bool(persisted), history)

    # the frontend dedupes REST history against live events on this id
    same_id = bool(persisted) and persisted[0]["id"] == event.get("event_id")
    report("stored message id equals ws event_id", same_id)

    # A recipient learns the message's number from the event itself, which is
    # how it will tell whether it has missed one
    numbered = (
        same_id
        and event.get("metadata", {}).get("seq") == persisted[0]["seq"]
        and event["metadata"].get("change_seq") == persisted[0]["change_seq"]
    )
    report("the event carries the stored sequence numbers", numbered, event)

    resumes = await resume_matches_rest(ctx["receiver"], ctx["sender"])

    ok = resumes and hijack_refused and url_token_refused and snapshot_matches and delivered and persisted and same_id and numbered
    return 0 if ok else 1


def report(name: str, ok: bool, detail=None) -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'' if ok else f' {detail}'}")


sys.exit(asyncio.run(main()))
