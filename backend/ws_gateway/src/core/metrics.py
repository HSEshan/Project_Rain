"""What autoscaling needs to know: how many sockets this gateway holds.

On a port of its own, because everything on the main one is reachable from the
internet under /ws. Off unless METRICS_PORT is set, which only `k8s/` does.
Prometheus reads it every few seconds and any path answers the same.
"""

import asyncio
from collections.abc import Callable
from contextlib import suppress

REQUEST_TIMEOUT_SECONDS = 5


def render(open_sockets: int) -> bytes:
    body = (
        "# TYPE rain_gateway_open_sockets gauge\n"
        f"rain_gateway_open_sockets {open_sockets}\n"
    )
    return (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: text/plain; version=0.0.4\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
        f"{body}"
    ).encode()


async def serve_metrics(port: int, open_sockets: Callable[[], int]) -> asyncio.Server:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                await reader.readuntil(b"\r\n\r\n")
                writer.write(render(open_sockets()))
                await writer.drain()
        writer.close()

    return await asyncio.start_server(answer, "0.0.0.0", port)
