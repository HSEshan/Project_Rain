"""What is sent while the worker is dead must arrive, in order, when it is back.

Runs in the ws_gateway container. `smoke.py` kills and starts the worker, so the
two take turns: this prints a word when it is ready for the next step, and
`smoke.py` answers with a line when that is done.
"""

import asyncio
import json
import sys

import websockets

ctx = json.loads(sys.argv[1])
TEXTS = [f"sent without a worker {n}" for n in range(20)]


def connect(user):
    return websockets.connect(
        "ws://ws_gateway:8000/",
        origin="http://localhost:8080",
        additional_headers={"Cookie": f"rain_access={user['token']}"},
    )


async def turn(done: str) -> None:
    print(done, flush=True)
    await asyncio.to_thread(sys.stdin.readline)


async def hear(socket, count: int, seconds: float) -> list[str]:
    """The texts that arrive, until there are `count` or the time is up."""
    heard = []
    try:
        async with asyncio.timeout(seconds):
            while len(heard) < count:
                frame = json.loads(await socket.recv())
                if frame.get("text") in TEXTS:
                    heard.append(frame["text"])
    except TimeoutError:
        pass
    return heard


async def main() -> bool:
    async with connect(ctx["receiver"]) as listening, connect(ctx["sender"]) as sending:
        for socket in (listening, sending):
            assert json.loads(await socket.recv())["event_type"] == "ready"
        await turn("connected")
        for text in TEXTS:
            await sending.send(
                json.dumps({"event_type": "message", "receiver_id": ctx["channel_id"], "text": text})
            )
        # Proves the worker really was gone, or the rest would prove nothing
        early = await hear(listening, 1, 2)
        await turn("sent")
        late = await hear(listening, len(TEXTS), 30)

    checks = {
        "nothing arrives while the worker is dead": not early,
        "all of it arrives, in order, once it is back": late == TEXTS,
    }
    for name, passed in checks.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}{'' if passed else f' {early} {late}'}")
    return all(checks.values())


sys.exit(0 if asyncio.run(main()) else 1)
