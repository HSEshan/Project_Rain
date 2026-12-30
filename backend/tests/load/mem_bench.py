"""Server memory per idle websocket, for the two server stacks.

    python3 mem_bench.py server starlette|websockets N PORT
    python3 mem_bench.py client N PORT

The server prints its RSS before any connection and once N are open and idle.
Linux only (reads /proc/self/status).
"""

import asyncio
import gc
import json
import os
import sys


def rss_kb() -> int:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return 0


def RUN(coro):
    import uvloop

    return asyncio.run(coro, loop_factory=uvloop.new_event_loop)


async def report_when(n, count, before, label):
    while count() < n:
        await asyncio.sleep(0.2)
    await asyncio.sleep(3)
    gc.collect()
    after = rss_kb()
    print(
        json.dumps(
            {
                "stack": label,
                "sockets": n,
                "rss_before_mb": round(before / 1024, 1),
                "rss_after_mb": round(after / 1024, 1),
                "kb_per_socket": round((after - before) / n, 1),
            }
        ),
        flush=True,
    )


def starlette_server(n, port):
    import uvicorn
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect

    app = FastAPI()
    sockets: set = set()

    @app.websocket("/ws")
    async def endpoint(ws: WebSocket):
        await ws.accept()
        sockets.add(ws)
        try:
            while True:
                # Same shape as the gateway's loop: a receive under a timeout
                await asyncio.wait_for(ws.receive_text(), timeout=3600)
        except (WebSocketDisconnect, TimeoutError):
            pass
        finally:
            sockets.discard(ws)

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            ws="websockets",
            ws_per_message_deflate=False,
            log_level="warning",
        )
    )

    async def main():
        task = asyncio.create_task(server.serve())
        await asyncio.sleep(1)
        before = rss_kb()
        await report_when(n, lambda: len(sockets), before, "uvicorn+starlette (today)")
        server.should_exit = True
        await task

    RUN(main())


def websockets_server(n, port):
    from websockets.asyncio.server import serve

    conns: set = set()

    async def handler(conn):
        conns.add(conn)
        try:
            async for _ in conn:
                pass
        finally:
            conns.discard(conn)

    async def main():
        async with serve(handler, "127.0.0.1", port, compression=None):
            await asyncio.sleep(1)
            before = rss_kb()
            await report_when(n, lambda: len(conns), before, "websockets asyncio server")

    RUN(main())


async def client(n, port, hold):
    from websockets.asyncio.client import connect

    conns = []
    for _conn in range(n):
        for _ in range(60):
            try:
                conns.append(await connect(f"ws://127.0.0.1:{port}/ws", compression=None))
                break
            except OSError:
                await asyncio.sleep(0.5)
    await asyncio.sleep(hold)
    for c in conns:
        await c.close()


if __name__ == "__main__":
    if sys.argv[1] == "server":
        n, port = int(sys.argv[3]), int(sys.argv[4])
        (starlette_server if sys.argv[2] == "starlette" else websockets_server)(n, port)
    else:
        RUN(client(int(sys.argv[2]), int(sys.argv[3]), 12))
