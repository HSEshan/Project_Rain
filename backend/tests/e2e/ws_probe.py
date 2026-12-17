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
        additional_headers={"Cookie": f"token={user['token']}"},
    )


async def refused(origin: str | None) -> bool:
    try:
        async with connect(ctx["receiver"], origin):
            return False
    except websockets.InvalidStatus as e:
        return e.response.status_code == 403


async def main() -> int:
    hijack_refused = await refused("https://evil.example") and await refused(None)
    report("the cookie opens no socket for another site's page", hijack_refused)

    # A tab loaded before the cookie was used. Goes with `?token=` (Phase 26 C1)
    async with websockets.connect(f"{GATEWAY}?token={ctx['receiver']['token']}"):
        report("a token in the query string still connects", True)

    async with connect(ctx["receiver"]) as receiver:
        async with connect(ctx["sender"]) as sender:
            # both sockets must be registered in redis before the send
            await asyncio.sleep(1)
            await sender.send(
                json.dumps(
                    {"event_type": "message", "receiver_id": CHANNEL, "text": TEXT}
                )
            )
            try:
                raw = await asyncio.wait_for(receiver.recv(), timeout=10)
            except asyncio.TimeoutError:
                print("  FAIL  second client received the message (timed out)")
                return 1

    event = json.loads(raw)
    delivered = event.get("text") == TEXT and event.get("receiver_id") == CHANNEL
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

    ok = hijack_refused and delivered and persisted and same_id and numbered
    return 0 if ok else 1


def report(name: str, ok: bool, detail=None) -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'' if ok else f' {detail}'}")


sys.exit(asyncio.run(main()))
