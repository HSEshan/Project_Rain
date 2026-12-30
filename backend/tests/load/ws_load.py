"""Concurrent websocket users against a deployed stack.

Each simulated user holds one socket, as a signed-in tab does, and sends a chat
message into its room every `--interval` seconds (jittered). Every message
carries its send time, so each delivery to every member of the room, the
sender's own echo included, is one latency sample for the whole path:
gateway ingest, batch, Postgres, outbox, relay, Redis, gateway fan-out.

    python ws_load.py --tokens tokens.json --url wss://host/ws --users 500 \\
        --ramp 25 --hold 120 --interval 30 --out result.json

`--check` turns it into a test, which is how CI runs it: exit 1 if anyone was
refused or dropped, if a message sent while everyone was connected did not reach
each member of its room exactly once, or if the median is over `--max-p50` ms (one
pause of a shared machine moves p95, not the median).

Tokens come from `seed.py tokens`. Needs only `websockets`.
"""

import argparse
import asyncio
import json
import pathlib
import random
import statistics
import sys
import time
from collections import Counter

import websockets

TAG = "lt|"
# For the last messages to arrive before anyone hangs up
DRAIN_SECONDS = 3


class Stats:
    def __init__(self) -> None:
        self.connected = 0
        self.connect_failures = 0
        self.connect_times: list[float] = []
        self.closed = 0
        self.close_codes: dict[str, int] = {}
        self.sent = 0
        self.received = 0
        self.rate_limited = 0
        self.latencies: list[float] = []
        self.errors: dict[str, int] = {}
        # Text (unique per message) to its room, and to how often it arrived
        self.rooms: dict[str, str] = {}
        self.arrivals: Counter[str] = Counter()

    def error(self, kind: str) -> None:
        self.errors[kind] = self.errors.get(kind, 0) + 1


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(p * len(ordered)))] * 1000, 1)


def problems(
    stats: Stats, accounts: list[dict], everyone_since: float, max_p50: float, p50: float | None
) -> list[str]:
    """What `--check` fails on. Messages from before everyone was connected are left out."""
    members = Counter(a["channel"] for a in accounts)
    counted = {
        t: room for t, room in stats.rooms.items() if float(t.split("|")[1]) >= everyone_since
    }
    missing = sum(max(0, members[room] - stats.arrivals[t]) for t, room in counted.items())
    repeated = sum(max(0, stats.arrivals[t] - members[room]) for t, room in counted.items())
    found = {
        "nothing was sent": not counted,
        f"{stats.connect_failures} of {len(accounts)} could not connect: {stats.errors}": stats.connect_failures,
        f"{stats.closed} were disconnected: {stats.close_codes}": stats.closed,
        f"{stats.rate_limited} messages were rate limited": stats.rate_limited,
        f"{missing} deliveries missing, of {len(counted)} messages": missing,
        f"{repeated} deliveries repeated": repeated,
        f"p50 {p50} ms is over {max_p50} ms": p50 is None or p50 > max_p50,
    }
    return [text for text, wrong in found.items() if wrong]


async def user(
    url: str,
    account: dict,
    stats: Stats,
    interval: float,
    quiet: asyncio.Event,
    stop: asyncio.Event,
) -> None:
    """Sends until `quiet`, and listens until `stop`."""
    # What a browser on the deployed app sends (`backend/libs/libs/cookies.py`)
    secure = url.startswith("wss://")
    origin = ("https://" if secure else "http://") + url.split("/")[2]
    cookie = "__Host-rain_access" if secure else "rain_access"
    started = time.perf_counter()
    try:
        ws = await asyncio.wait_for(
            websockets.connect(
                url,
                origin=origin,
                additional_headers={"Cookie": f"{cookie}={account['token']}"},
                max_size=2**20,
                open_timeout=20,
            ),
            timeout=30,
        )
    except Exception as exc:
        stats.connect_failures += 1
        stats.error(type(exc).__name__)
        return
    stats.connected += 1
    stats.connect_times.append(time.perf_counter() - started)

    async def reader() -> None:
        async for raw in ws:
            frame = json.loads(raw)
            if (
                frame.get("metadata", {})
                and (frame.get("metadata") or {}).get("action") == "rate_limited"
            ):
                stats.rate_limited += 1
                continue
            text = frame.get("text") or ""
            if frame.get("event_type") == "message" and text.startswith(TAG):
                stats.received += 1
                stats.arrivals[text] += 1
                stats.latencies.append(time.time() - float(text.split("|")[1]))

    async def writer() -> None:
        # Spread first sends across the interval so a ramp does not become a
        # synchronised burst every `interval` seconds.
        await asyncio.sleep(random.uniform(0, interval))
        while not quiet.is_set():
            text = f"{TAG}{time.time()}|{account['id'][:8]}"
            payload = {
                "event_type": "message",
                "target_type": "channel",
                "target_id": account["channel"],
                "text": text,
            }
            await ws.send(json.dumps(payload))
            stats.sent += 1
            stats.rooms[text] = account["channel"]
            await asyncio.sleep(interval * random.uniform(0.8, 1.2))
        await stop.wait()

    tasks = [asyncio.create_task(reader()), asyncio.create_task(writer())]
    stop_task = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([*tasks, stop_task], return_when=asyncio.FIRST_COMPLETED)
    for t in [*tasks, stop_task]:
        t.cancel()
    if stop_task not in done:
        stats.closed += 1
        code = str(ws.close_code)
        stats.close_codes[code] = stats.close_codes.get(code, 0) + 1
    try:
        await asyncio.wait_for(ws.close(), timeout=5)
    except Exception:
        pass


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--users", type=int, required=True)
    ap.add_argument("--ramp", type=float, default=25, help="new connections per second")
    ap.add_argument("--hold", type=float, default=120, help="seconds at full load")
    ap.add_argument("--interval", type=float, default=30, help="seconds between a user's messages")
    ap.add_argument(
        "--warmup",
        type=float,
        default=0,
        help="seconds after the ramp left out of the steady numbers",
    )
    ap.add_argument(
        "--check", action="store_true", help="exit 1 on any loss, repeat, disconnect or slow median"
    )
    ap.add_argument("--max-p50", type=float, default=250, help="ms, for --check")
    ap.add_argument("--out")
    args = ap.parse_args()

    accounts = json.loads(pathlib.Path(args.tokens).read_text())[: args.users]
    stats = Stats()
    quiet, stop = asyncio.Event(), asyncio.Event()
    tasks = []
    t0 = time.time()

    async def report() -> None:
        last = 0
        while True:
            await asyncio.sleep(10)
            recent = stats.latencies[last:]
            last = len(stats.latencies)
            print(
                f"t={time.time() - t0:5.0f}s conn={stats.connected - stats.closed} "
                f"fail={stats.connect_failures} closed={stats.closed} sent={stats.sent} "
                f"recv={stats.received} p50={pct(recent, 0.5)} p95={pct(recent, 0.95)} "
                f"p99={pct(recent, 0.99)} max={pct(recent, 1)} rl={stats.rate_limited}",
                flush=True,
            )

    reporter = asyncio.create_task(report())
    # A comma-separated list spreads users across several entry points (e.g.
    # several SSH tunnels, each of which caps its own channel count).
    urls = args.url.split(",")
    for i, account in enumerate(accounts):
        url = urls[i % len(urls)]
        tasks.append(asyncio.create_task(user(url, account, stats, args.interval, quiet, stop)))
        await asyncio.sleep(1 / args.ramp)
    while stats.connected + stats.connect_failures < len(accounts):
        await asyncio.sleep(0.05)
    ramp_done = time.time()
    await asyncio.sleep(args.warmup)
    # Latency samples from the ramp are kept separately: the steady state is the
    # number that answers "how many users can it hold".
    steady_from = len(stats.latencies)
    await asyncio.sleep(args.hold)
    steady = stats.latencies[steady_from:]
    quiet.set()
    await asyncio.sleep(DRAIN_SECONDS)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    reporter.cancel()

    summary = {
        "users": args.users,
        "interval_s": args.interval,
        "ramp_per_s": args.ramp,
        "ramp_s": round(ramp_done - t0, 1),
        "warmup_s": args.warmup,
        "hold_s": args.hold,
        "connected": stats.connected,
        "connect_failures": stats.connect_failures,
        "errors": stats.errors,
        "dropped_during_run": stats.closed,
        "close_codes": stats.close_codes,
        "connect_ms_p50": pct(stats.connect_times, 0.5),
        "connect_ms_p95": pct(stats.connect_times, 0.95),
        "sent": stats.sent,
        "received": stats.received,
        "rate_limited": stats.rate_limited,
        "steady_samples": len(steady),
        "steady_ms": {
            "p50": pct(steady, 0.5),
            "p95": pct(steady, 0.95),
            "p99": pct(steady, 0.99),
            "max": pct(steady, 1),
            "mean": round(statistics.mean(steady) * 1000, 1) if steady else None,
        },
    }
    print(json.dumps(summary, indent=2))
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(summary, indent=2))
    if args.check:
        found = problems(stats, accounts, ramp_done, args.max_p50, summary["steady_ms"]["p50"])
        if len(accounts) < args.users:
            found.append(f"only {len(accounts)} accounts in {args.tokens}")
        print(
            "\n".join(f"FAIL  {p}" for p in found)
            or "PASS  every message reached everyone in its room once"
        )
        sys.exit(1 if found else 0)


if __name__ == "__main__":
    asyncio.run(main())
