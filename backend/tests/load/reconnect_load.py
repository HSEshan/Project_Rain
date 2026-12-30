"""Users who reconnect like the web app does, to see what losing a gateway costs.

Everyone holds a socket and sends into their room every `--interval` seconds.
When a socket closes, its user waits as `WebsocketProvider.tsx` does, connects
again (to another gateway, through the load balancer) and sends one `resume`
with the last number they hold. At the end everyone must hold every message of
their room.

    python reconnect_load.py --tokens tokens.json --url ws://host/ws --origin http://host

It does not take the gateway away: `k8s/local/gateway_loss.py` does, once this
has printed CONNECTED. Exits 1 if a message is missing from anyone.

A socket accepts a message while the other end is closing, and that message is
gone. So, again like the web app (`shared/unseenMessages.ts`), each is kept until
it comes back and sent again after a reconnect. `--no-resend` shows what that is
worth: `never_saved` counts the messages nobody ever got.
"""

import argparse
import asyncio
import json
import pathlib
import random
import sys
import time
from collections import Counter
from uuid import uuid4

import websockets

TAG = "rl|"
FIRST_DELAY, MAX_DELAY = 1, 30


class User:
    def __init__(self, account: dict) -> None:
        self.token, self.channel = account["token"], account["channel"]
        self.id = account["id"]
        self.cursor: int | None = None
        self.held: dict[int, str] = {}
        self.connects = self.resumes = self.behind = 0
        self.away: list[float] = []
        self.online = asyncio.Event()
        # Sent and not seen to come back: message id to frame
        self.unseen: dict[str, str] = {}
        self.resent = 0

    def hold(self, id_: str, seq: int, text: str) -> None:
        self.unseen.pop(id_, None)
        self.cursor = max(self.cursor or 0, seq)
        if text.startswith(TAG):
            self.held[seq] = text

    def read(self, frame: dict) -> None:
        if frame.get("event_type") == "message" and frame.get("target_id") == self.channel:
            self.hold(frame["event_id"], frame["metadata"]["seq"], frame["text"])
        elif frame.get("event_type") == "resumed":
            feed = frame["channels"].get(self.channel)
            if feed is None or feed["has_more"] or feed.get("reload"):
                self.behind += 1  # the web app would ask rest_api for the rest
            for row in (feed or {}).get("changes", []):
                self.hold(row["id"], row["seq"], row["content"])


async def stay_connected(user: User, args, closes: Counter, stop: asyncio.Event) -> None:
    failures, left = 0, None
    while not stop.is_set():
        try:
            async with websockets.connect(
                args.url,
                origin=args.origin,
                additional_headers={"Cookie": f"rain_access={user.token}"},
                open_timeout=20,
            ) as ws:
                # Before anything live can move it on
                cursor = user.cursor
                ready = json.loads(await ws.recv())
                if cursor is None:
                    states = ready["snapshot"]["read_states"]
                    user.cursor = next(
                        s["last_message_seq"] for s in states if s["channel_id"] == user.channel
                    )
                else:
                    await ws.send(
                        json.dumps({"event_type": "resume", "cursors": {user.channel: cursor}})
                    )
                    user.resumes += 1
                    if args.resend:
                        for frame in user.unseen.values():
                            await ws.send(frame)
                            user.resent += 1
                if left is not None:
                    user.away.append(time.perf_counter() - left)
                user.connects += 1
                failures = 0
                user.socket = ws
                user.online.set()
                async for raw in ws:
                    user.read(json.loads(raw))
        except (OSError, TimeoutError, websockets.WebSocketException) as error:
            if not user.online.is_set():
                closes[type(error).__name__] += 1
        if stop.is_set():
            return
        if user.online.is_set():
            closes[str(user.socket.close_code)] += 1
            user.online.clear()
            left = time.perf_counter()
        base = min(FIRST_DELAY * 2 ** min(failures, 5), MAX_DELAY)
        failures += 1
        await asyncio.sleep(base / 2 + random.uniform(0, base / 2))


async def talk(user: User, interval: float, sent: dict[str, str], quiet: asyncio.Event) -> None:
    await asyncio.sleep(random.uniform(0, interval))
    number = 0
    while not quiet.is_set():
        if user.online.is_set():
            number += 1
            text, id_ = f"{TAG}{user.id}|{number}", str(uuid4())
            frame = {"id": id_, "event_type": "message", "target_id": user.channel, "text": text}
            user.unseen[id_] = json.dumps(frame)
            try:
                await user.socket.send(user.unseen[id_])
                sent[text] = user.channel
            except websockets.WebSocketException:
                del user.unseen[id_]  # refused by a closed socket: the web app says so
        await asyncio.sleep(interval * random.uniform(0.8, 1.2))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--origin", required=True, help="the site's own address")
    ap.add_argument(
        "--hold", type=float, default=30, help="seconds of sending once everyone is connected"
    )
    ap.add_argument("--settle", type=float, default=8, help="seconds of quiet before counting")
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--no-resend", dest="resend", action="store_false")
    args = ap.parse_args()

    users = [User(account) for account in json.loads(pathlib.Path(args.tokens).read_text())]
    closes: Counter = Counter()
    sent: dict[str, str] = {}
    quiet, stop = asyncio.Event(), asyncio.Event()
    sockets = []
    for user in users:
        sockets.append(asyncio.create_task(stay_connected(user, args, closes, stop)))
        await asyncio.sleep(0.01)
    async with asyncio.timeout(60):
        for user in users:
            await user.online.wait()
    print("CONNECTED", flush=True)
    talking = [asyncio.create_task(talk(user, args.interval, sent, quiet)) for user in users]
    await asyncio.sleep(args.hold)
    quiet.set()
    await asyncio.gather(*talking)
    await asyncio.sleep(args.settle)

    # What anyone holds was saved, so everyone in that room must hold it
    rooms: dict[str, dict[int, str]] = {}
    for user in users:
        rooms.setdefault(user.channel, {}).update(user.held)
    missing = sum(len(rooms[user.channel].keys() - user.held.keys()) for user in users)
    saved = Counter(text for room in rooms.values() for text in room.values())
    away = sorted(seconds for user in users for seconds in user.away)
    result = {
        "users": len(users),
        "sent": len(sent),
        "saved": len(saved),
        "never_saved": len(sent.keys() - saved.keys()),
        "sent_again": sum(user.resent for user in users),
        "saved_twice": sum(1 for count in saved.values() if count > 1),
        "missing_from_someone": missing,
        "offline_at_the_end": sum(not user.online.is_set() for user in users),
        "disconnected": sum(user.connects > 1 for user in users),
        "disconnected_more_than_once": sum(user.connects > 2 for user in users),
        "resumes": sum(user.resumes for user in users),
        "resume_was_not_enough": sum(user.behind for user in users),
        "closes": dict(closes),
        "seconds_away_p50": round(away[len(away) // 2], 2) if away else None,
        "seconds_away_max": round(away[-1], 2) if away else None,
    }
    print(json.dumps(result, indent=2), flush=True)
    bad = (
        "disconnected_more_than_once",
        "never_saved",
        "saved_twice",
        "missing_from_someone",
        "offline_at_the_end",
        "resume_was_not_enough",
    )
    failed = [key for key in bad if result[key]] + ([] if sent else ["nothing was sent"])
    print(f"FAIL  {', '.join(failed)}" if failed else "PASS  everyone holds every message once")
    stop.set()
    for task in sockets:
        task.cancel()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    asyncio.run(main())
