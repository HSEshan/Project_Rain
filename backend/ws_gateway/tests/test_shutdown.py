"""Exercise both stop paths against Uvicorn's real transport and signal handlers."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI, WebSocket
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

GATEWAY = Path(__file__).resolve().parents[1]


def make_app():
    from src.core import setup
    from test_event_queue import message

    ended = asyncio.Event()
    bus = mock.Mock(messages=asyncio.Queue(), run=ended.wait)
    setup.FanoutBus = mock.Mock(return_value=bus)
    setup.RedisManager = mock.Mock(return_value=mock.AsyncMock())
    setup.engine = mock.MagicMock()
    setup.settings.METRICS_PORT = 0
    queue = setup.event_queue

    async def save(batch):
        # Keep the last write in flight until stop_batch_processor starts the drain.
        await queue._stopping.wait()
        for events in batch.values():
            for event in events:
                sys.stdout.write(f"saved {event.text}\n")
                sys.stdout.flush()

    setup.event_dispatcher.dispatch_events = save
    app = FastAPI(lifespan=setup.lifespan)
    blocked = asyncio.Event()

    @app.websocket("/slow")
    async def slow(ws: WebSocket):
        await ws.accept()
        setup.websocket_manager.clients["slow"] = {ws}
        frame = bytes(65536)
        for _ in range(256):
            timer = asyncio.get_running_loop().call_later(0.1, blocked.set)
            try:
                await ws.send_bytes(frame)
            finally:
                timer.cancel()
        raise AssertionError("Failed to fill the socket")

    @app.websocket("/normal")
    async def normal(ws: WebSocket):
        await ws.accept()
        setup.websocket_manager.clients["normal"] = {ws}
        await blocked.wait()
        await ws.send_text("ready")
        await queue.enqueue_event(message(int(await ws.receive_text())))
        await ws.send_text("accepted")
        if await ws.receive_text() == "fail":
            ended.set()
        await ws.receive()

    return app


@unittest.skipUnless(os.name == "posix" and hasattr(signal, "SIGTERM"), "needs POSIX SIGTERM")
class ShutdownTest(unittest.TestCase):
    def test_planned(self):
        self.check_stop("planned", 1012)

    def test_delivery_failure(self):
        self.check_stop("fail", 1013)

    def check_stop(self, mode, code):
        cmd = json.loads((GATEWAY / "Dockerfile.prod").read_text().split("\nCMD ")[1])
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            url = f"ws://127.0.0.1:{listener.getsockname()[1]}"
            fd = listener.fileno()
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "test_shutdown:make_app",
                    "--factory",
                    "--log-level",
                    "critical",
                    "--app-dir",
                    "tests",
                    "--fd",
                    str(fd),
                    *cmd[2:],
                ],
                cwd=GATEWAY,
                pass_fds=(fd,),
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                # Once this queue fills, websockets stops reading from TCP.
                peer = socket.socket()
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                peer.connect(listener.getsockname())
                slow = connect(
                    url + "/slow", sock=peer, max_queue=1, open_timeout=8, close_timeout=0.1
                )
                try:
                    with connect(url + "/normal", proxy=None, close_timeout=0.5) as client:
                        self.assertEqual(client.recv(timeout=3), "ready")
                        client.send("42")
                        self.assertEqual(client.recv(timeout=2), "accepted")
                        start = time.monotonic()
                        client.send(mode)
                        if mode == "planned":
                            process.send_signal(signal.SIGTERM)
                        with self.assertRaises(ConnectionClosed) as closed:
                            client.recv(timeout=3)
                        self.assertEqual(closed.exception.rcvd.code, code)
                        output, _ = process.communicate(timeout=6 - (time.monotonic() - start))
                        elapsed = time.monotonic() - start
                        sys.stderr.write(f"{mode}: {code}, exited in {elapsed:.3f}s\n")
                        self.assertLess(elapsed, 6)
                        self.assertIn("saved 42", output)
                        self.assertIn(process.returncode, (0, -signal.SIGTERM))
                finally:
                    slow.close()
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
