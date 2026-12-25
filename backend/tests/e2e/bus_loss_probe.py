"""A gateway that loses its event bus must not lose an event for anyone.

Runs in the ws_gateway container, driven by `smoke.py`. Kills every pub/sub
connection in Redis, sends a message before the gateway is back, and checks that
the client is told to reconnect (1012) and gets the message on the way.
"""

import asyncio
import json
import os
import sys

import websockets
from redis.asyncio import Redis

ctx = json.loads(sys.argv[1])
CHANNEL = ctx["channel_id"]


def connect(user):
    return websockets.connect(
        "ws://ws_gateway:8000/",
        origin="http://localhost:8080",
        additional_headers={"Cookie": f"rain_access={user['token']}"},
    )


async def until(socket, wanted):
    async with asyncio.timeout(15):
        while True:
            frame = json.loads(await socket.recv())
            if wanted(frame):
                return frame


async def main() -> bool:
    redis = Redis(host=os.environ["REDIS_HOST"], port=int(os.environ["REDIS_PORT"]))
    async with connect(ctx["receiver"]) as listening, connect(ctx["sender"]) as sending:
        for socket in (listening, sending):
            await until(socket, lambda f: f["event_type"] == "ready")
        await sending.send(message("before the loss"))
        seen = await until(listening, lambda f: f.get("text") == "before the loss")

        killed = await redis.execute_command("CLIENT", "KILL", "TYPE", "pubsub")
        await sending.send(message("while it was gone"))
        try:
            await until(listening, lambda f: False)
        except websockets.ConnectionClosed as closed:
            code = closed.rcvd and closed.rcvd.code

    async with connect(ctx["receiver"]) as back:
        await until(back, lambda f: f["event_type"] == "ready")
        cursor = seen["metadata"]["change_seq"]
        await back.send(json.dumps({"event_type": "resume", "cursors": {CHANNEL: cursor}}))
        resumed = await until(back, lambda f: f["event_type"] == "resumed")

    checks = {
        "the gateway holds a pub/sub connection to lose": killed >= 1,
        "clients are asked to reconnect": code == 1012,
        "and get what they missed": "while it was gone" in json.dumps(resumed),
    }
    for name, passed in checks.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    return all(checks.values())


def message(text: str) -> str:
    return json.dumps({"event_type": "message", "receiver_id": CHANNEL, "text": text})


sys.exit(0 if asyncio.run(main()) else 1)
