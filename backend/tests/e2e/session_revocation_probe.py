"""Signing out on one device, as that device and as the other one see it.

Runs inside the ws_gateway container, driven by `smoke.py`, with two sign-ins of
one account: `laptop`, which signs out, and `phone`, which must not notice.
"""

import asyncio
import json
import sys
import urllib.error
import urllib.request

import websockets

ctx = json.loads(sys.argv[1])
ok = True


def report(name: str, passed: bool, detail="") -> None:
    global ok
    ok = ok and passed
    print(f"  {'PASS' if passed else 'FAIL'}  {name}{'' if passed else f' {detail}'}")


def connect(token: str):
    return websockets.connect(
        "ws://ws_gateway:8000/",
        origin="http://localhost:8080",
        additional_headers={"Cookie": f"rain_access={token}"},
    )


def status_of(method: str, path: str, headers: dict) -> int:
    request = urllib.request.Request(
        f"http://rest_api:8000{path}", method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status
    except urllib.error.HTTPError as e:
        return e.code


def rest(token: str) -> int:
    return status_of("GET", "/channels/me", {"Authorization": f"Bearer {token}"})


async def closed_with(socket, seconds: float) -> int | None:
    """The close code, or None if it is still open. Frames are skipped."""
    try:
        async with asyncio.timeout(seconds):
            while True:
                await socket.recv()
    except websockets.ConnectionClosed as e:
        return e.rcvd.code if e.rcvd else 1006
    except TimeoutError:
        return None


async def main() -> None:
    laptop, phone = ctx["laptop"], ctx["phone"]
    async with connect(laptop) as laptop_ws, connect(phone) as phone_ws:
        await laptop_ws.recv()
        await phone_ws.recv()
        report("both sign-ins work", (rest(laptop), rest(phone)) == (200, 200))

        status_of("POST", "/auth/logout", {"Cookie": ctx["laptop_cookie"]})
        refused = rest(laptop)
        report("its access token is refused at once", refused == 401, refused)
        code = await closed_with(laptop_ws, 5)
        report("its open socket closes with 1008", code == 1008, code)

        async with connect(laptop) as again:
            code = await closed_with(again, 5)
        report("it cannot open another", code == 1008, code)

        # Long enough after the notice was delivered to mean something
        code = await closed_with(phone_ws, 1)
        report("the other sign-in keeps its socket", code is None, code)
        report("and its access token", rest(phone) == 200)


asyncio.run(main())
sys.exit(0 if ok else 1)
