"""Everyone connects at once, as after a gateway restart.

Each user opens a socket somewhere in the first `--spread` seconds (a browser
waits 0.5 to 1 s after its first lost connection), waits for `READY` and asks to
`resume` its one channel. Nobody retries, so a refusal is counted, not hidden.

    python connect_wave.py --tokens tokens.json --url ws://host/ws --users 2000

A `READY` without a snapshot is one the gateway gave up on: that browser then
asks rest_api for everything instead, which is the more expensive way.

Tokens come from `seed.py tokens`. Needs only `websockets`. Several processes, so
that the client is not what is being measured.
"""

import argparse
import asyncio
import json
import multiprocessing
import pathlib
import random
import time
from collections import Counter

import websockets


async def user(
    url: str, origin: str, account: dict, begin: float, spread: float, everyone_in: asyncio.Event
):
    """(seconds to READY, whether it had a snapshot, seconds to resumed) or the error."""
    await asyncio.sleep(max(0, begin - time.time()) + random.uniform(0, spread))
    cookie = "__Host-rain_access" if origin.startswith("https://") else "rain_access"
    started = time.time()
    try:
        async with websockets.connect(
            url,
            origin=origin,
            additional_headers={"Cookie": f"{cookie}={account['token']}"},
            open_timeout=60,
            compression=None,
        ) as ws:

            async def answer(kind: str) -> dict:
                while (frame := json.loads(await asyncio.wait_for(ws.recv(), 60)))[
                    "event_type"
                ] != kind:
                    pass
                return frame

            snapshot = (await answer("ready"))["snapshot"]
            ready = time.time()
            await ws.send(json.dumps({"event_type": "resume", "cursors": {account["channel"]: 0}}))
            feeds = (await answer("resumed"))["channels"]
            result = (started, ready, snapshot is not None, time.time(), bool(feeds))
            await everyone_in.wait()
            return result
    except Exception as error:
        return f"{type(error).__name__} {getattr(getattr(error, 'rcvd', None), 'code', '')}".strip()


def client(url, origin, accounts, begin, spread, hold, results):
    async def main():
        everyone_in = asyncio.Event()
        users = [
            asyncio.create_task(user(url, origin, a, begin, spread, everyone_in)) for a in accounts
        ]
        # Nobody leaves during the wave, which would be work of its own
        await asyncio.sleep(max(0, begin - time.time()) + hold)
        everyone_in.set()
        results.put(await asyncio.gather(*users))

    asyncio.run(main())


def pct(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(p * len(ordered)))] if ordered else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", required=True)
    ap.add_argument("--url", required=True, help="several, comma-separated, take turns")
    ap.add_argument("--origin", default="http://localhost:8080", help="the site's own address")
    ap.add_argument("--users", type=int, required=True)
    ap.add_argument("--spread", type=float, default=0.5, help="seconds everyone arrives within")
    ap.add_argument(
        "--hold", type=float, default=15, help="seconds to stay, longer than the wave takes"
    )
    ap.add_argument("--processes", type=int, default=4)
    args = ap.parse_args()

    accounts = json.loads(pathlib.Path(args.tokens).read_text())[: args.users]
    urls = args.url.split(",")
    results = multiprocessing.Queue()
    begin = time.time() + 3
    clients = [
        multiprocessing.Process(
            target=client,
            args=(
                urls[i % len(urls)],
                args.origin,
                accounts[i :: args.processes],
                begin,
                args.spread,
                args.hold,
                results,
            ),
        )
        for i in range(args.processes)
    ]
    for process in clients:
        process.start()
    done = [r for _ in clients for r in results.get()]
    ok = [r for r in done if not isinstance(r, str)]
    ready = [r[1] - r[0] for r in ok]
    print(
        f"{len(accounts)} users in {args.spread} s: {len(ok)} got in,"
        f" {sum(not r[2] for r in ok)} without a snapshot, {sum(not r[4] for r in ok)} resumes unanswered\n"
        f"  READY after p50 {pct(ready, 0.5):.2f}  p95 {pct(ready, 0.95):.2f}  max {pct(ready, 1):.2f} s;"
        f" the last one in {max((r[1] for r in ok), default=begin) - begin:.2f} s after the first;"
        f" all caught up at {max((r[3] for r in ok), default=begin) - begin:.2f} s"
    )
    if failures := Counter(r for r in done if isinstance(r, str)):
        print("  failed:", dict(failures))


if __name__ == "__main__":
    main()
