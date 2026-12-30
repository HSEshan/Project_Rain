"""Server CPU per delivered frame for four fan-out strategies.

    python fanout_bench.py server MODE N ROUNDS PORT
    python fanout_bench.py client N PORT

The server waits for N sockets, then sends ROUNDS events to all of them and
prints process CPU time per delivery. Compression is off in every mode, as in
the tuned gateway.
"""

import asyncio
import json
import os
import struct
import sys
import time
import uuid

import orjson


def RUN(coro):
    # BENCH_LOOP=uvloop runs on uvloop, as the tuned gateway does
    if os.environ.get("BENCH_LOOP") == "uvloop":
        import uvloop

        return asyncio.run(coro, loop_factory=uvloop.new_event_loop)
    return asyncio.run(coro)


EVENT = {
    "event_id": str(uuid.uuid4()),
    "event_type": "message",
    "sender_id": str(uuid.uuid4()),
    "target_type": "channel",
    "target_id": str(uuid.uuid4()),
    "text": "hey, are we still on for tonight? I can bring the board game",
    "metadata": {},
    "timestamp": "2026-11-29T04:12:00.000000+00:00",
}


def report(mode, n, rounds, cpu, wall):
    d = n * rounds
    print(
        json.dumps(
            {
                "mode": mode,
                "loop": os.environ.get("BENCH_LOOP", "asyncio"),
                "sockets": n,
                "deliveries": d,
                "cpu_us_per_delivery": round(cpu / d * 1e6, 2),
                "wall_s": round(wall, 2),
            }
        ),
        flush=True,
    )


async def run_rounds(mode, n, rounds, send_all):
    await asyncio.sleep(1)
    payload = orjson.dumps(EVENT).decode()
    c0, w0 = time.process_time(), time.perf_counter()
    for _ in range(rounds):
        await send_all(payload)
        await asyncio.sleep(0.02)  # let clients drain; not CPU time
    report(mode, n, rounds, time.process_time() - c0 - 0, time.perf_counter() - w0)


def starlette_server(mode, n, rounds, port):
    import uvicorn
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect

    app = FastAPI()
    sockets: set = set()
    done = asyncio.Event()

    async def send_gather(text):
        # What event_dispatcher does today: one coroutine per socket, gathered
        await asyncio.gather(*(ws.send_text(text) for ws in list(sockets)), return_exceptions=True)

    async def send_seq(text):
        for ws in list(sockets):
            await ws.send_text(text)

    send_all = send_gather if mode == "starlette_gather" else send_seq

    async def driver():
        await run_rounds(mode, n, rounds, send_all)
        done.set()

    @app.websocket("/ws")
    async def endpoint(ws: WebSocket):
        await ws.accept()
        sockets.add(ws)
        if len(sockets) == n:
            asyncio.get_running_loop().create_task(driver())
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            sockets.discard(ws)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        ws="websockets",
        ws_per_message_deflate=False,
        log_level="warning",
    )
    server = uvicorn.Server(config)

    async def main():
        task = asyncio.create_task(server.serve())
        await done.wait()
        await asyncio.sleep(0.5)
        server.should_exit = True
        await task

    RUN(main())


def websockets_server(mode, n, rounds, port):
    from websockets.asyncio.server import broadcast, serve
    from websockets.protocol import State

    conns: set = set()
    ready = asyncio.Event()

    def frame_once(text: str) -> bytes:
        # Unmasked server text frame, FIN set, no extensions: identical bytes
        # for every recipient, so built once.
        data = text.encode()
        length = len(data)
        if length < 126:
            header = struct.pack("!BB", 0x81, length)
        elif length < 65536:
            header = struct.pack("!BBH", 0x81, 126, length)
        else:
            header = struct.pack("!BBQ", 0x81, 127, length)
        return header + data

    async def send_broadcast(text):
        broadcast(conns, text)

    async def send_frame_once(text):
        frame = frame_once(text)
        for c in conns:
            if c.protocol.state is State.OPEN:
                c.transport.write(frame)

    send_all = send_broadcast if mode == "ws_broadcast" else send_frame_once

    async def handler(conn):
        conns.add(conn)
        if len(conns) == n:
            ready.set()
        try:
            async for _ in conn:
                pass
        finally:
            conns.discard(conn)

    async def main():
        async with serve(handler, "127.0.0.1", port, compression=None, max_queue=None):
            await ready.wait()
            await run_rounds(mode, n, rounds, send_all)
            await asyncio.sleep(0.5)

    RUN(main())


async def client(n, port, expected):
    from websockets.asyncio.client import connect

    got = 0
    finished = asyncio.Event()

    async def one(i):
        nonlocal got
        for _ in range(60):
            try:
                ws = await connect(
                    f"ws://127.0.0.1:{port}/ws", compression=None, max_queue=None, open_timeout=60
                )
                break
            except OSError:
                await asyncio.sleep(0.5)
        else:
            return
        async with ws:
            try:
                async for _ in ws:
                    got += 1
                    if got >= expected:
                        finished.set()
            except Exception:
                pass

    tasks = []
    for i in range(n):
        tasks.append(asyncio.create_task(one(i)))
        if i % 50 == 49:
            await asyncio.sleep(0.05)
    try:
        await asyncio.wait_for(finished.wait(), timeout=600)
    except TimeoutError:
        pass
    print(json.dumps({"client_received": got, "expected": expected}), flush=True)
    for t in tasks:
        t.cancel()


if __name__ == "__main__":
    role = sys.argv[1]
    if role == "server":
        mode, n, rounds, port = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
        (starlette_server if mode.startswith("starlette") else websockets_server)(
            mode, n, rounds, port
        )
    else:
        n, port, expected = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
        RUN(client(n, port, expected))
