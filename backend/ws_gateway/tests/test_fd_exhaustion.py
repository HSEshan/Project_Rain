"""The gateway survives running out of file descriptors (Phase 23).

At 976 sockets against a limit of 1024 the 2026-11-28 load test hit `EMFILE`,
and latency collapsed for everyone (`backend/tests/load/README.md`). Two
defences, both in `src/core/capacity.py`, are checked here without really
exhausting descriptors:

- a ceiling on open websockets below the descriptor limit, past which a
  connect is closed with 1013 and nothing is registered;
- a loop exception handler that logs `EMFILE`/`ENFILE` at most once per
  interval, on a real asyncio server whose listening socket fails `accept()`.

    cd backend/ws_gateway && python -m unittest discover -s tests
"""

import asyncio
import errno
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import capacity  # noqa: E402
from src.core import setup as setup_module  # noqa: E402
from src.core.capacity import (  # noqa: E402
    MIN_FD_RESERVE,
    RateLimitedLog,
    install_fd_exhaustion_handler,
    is_fd_exhaustion,
    resolve_socket_cap,
)
from src.websocket import manager as manager_module  # noqa: E402
from src.websocket.manager import (  # noqa: E402
    MAX_SOCKETS_PER_USER,
    WS_1013_TRY_AGAIN_LATER,
    websocket_manager,
)
from test_routing_race import CHANNELS, ENDPOINT, FakeRedis  # noqa: E402
from test_socket_lifecycle import (  # noqa: E402
    USER,
    FailingRedis,
    ScriptedSocket,
    client_disconnect,
    run,
)


def emfile():
    return OSError(errno.EMFILE, "Too many open files")


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class SocketCap(unittest.TestCase):
    def test_derived_from_the_descriptor_limit(self):
        self.assertEqual(resolve_socket_cap(0, 65536), 65536 - 6553)
        # Below where the 2026-11-28 load test fell over (976)
        self.assertEqual(resolve_socket_cap(0, 1024), 1024 - MIN_FD_RESERVE)
        self.assertLess(resolve_socket_cap(0, 1024), 976)

    def test_small_limits_keep_a_fixed_floor_of_spare_descriptors(self):
        # Refused and half-open sockets are not counted against the cap and
        # live in the reserve; at Docker's default 1024 a tenth (102) is thin.
        self.assertEqual(MIN_FD_RESERVE, 256)
        self.assertEqual(resolve_socket_cap(0, 1024), 768)
        self.assertEqual(resolve_socket_cap(0, 4096), 4096 - 409)

    def test_a_tiny_limit_still_admits_one(self):
        self.assertEqual(resolve_socket_cap(0, 64), 1)

    def test_configured_value_wins(self):
        self.assertEqual(resolve_socket_cap(500, 65536), 500)
        self.assertEqual(resolve_socket_cap(500, None), 500)

    def test_negative_or_unknown_limit_means_no_ceiling(self):
        self.assertIsNone(resolve_socket_cap(-1, 65536))
        self.assertIsNone(resolve_socket_cap(0, None))


class RateLimitedLogTest(unittest.TestCase):
    def test_once_per_interval_with_a_count_of_the_rest(self):
        clock = FakeClock()
        log = RateLimitedLog(10, clock=clock)

        self.assertEqual(log.ready(), 0)
        self.assertIsNone(log.ready())
        clock.now = 9.9
        self.assertIsNone(log.ready())
        clock.now = 10.0
        self.assertEqual(log.ready(), 2)
        self.assertIsNone(log.ready())
        clock.now = 30
        self.assertEqual(log.ready(), 1)


class ExhaustionHandler(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self.loop.close)

    def test_recognises_emfile_and_enfile_only(self):
        self.assertTrue(is_fd_exhaustion(emfile()))
        self.assertTrue(is_fd_exhaustion(OSError(errno.ENFILE, "x")))
        self.assertFalse(is_fd_exhaustion(OSError(errno.ECONNRESET, "x")))
        self.assertFalse(is_fd_exhaustion(ValueError()))
        self.assertFalse(is_fd_exhaustion(None))

    def test_emfile_is_logged_once_per_interval(self):
        handler = install_fd_exhaustion_handler(
            self.loop, open_sockets=lambda: 7, interval=3600
        )
        context = {"message": "socket.accept() out of system resource",
                   "exception": emfile()}

        with mock.patch.object(capacity, "logger") as logger:
            for _ in range(50):
                handler(self.loop, context)

        self.assertEqual(logger.error.call_count, 1)
        kwargs = logger.error.call_args.kwargs
        self.assertEqual(kwargs["error"], "EMFILE")
        self.assertEqual(kwargs["sockets"], 7)
        self.assertEqual(kwargs["suppressed"], 0)

    def test_everything_else_goes_to_the_previous_handler(self):
        seen = []
        self.loop.set_exception_handler(lambda loop, ctx: seen.append(ctx))
        handler = install_fd_exhaustion_handler(self.loop)
        other = {"message": "boom", "exception": RuntimeError("boom")}

        handler(self.loop, other)
        handler(self.loop, {"message": "x", "exception": emfile()})

        self.assertEqual(seen, [other])

    def test_without_a_previous_handler_the_default_one_runs(self):
        handler = install_fd_exhaustion_handler(self.loop)
        with mock.patch.object(self.loop, "default_exception_handler") as default:
            handler(self.loop, {"message": "boom"})
        default.assert_called_once()


class FlakyListener(socket.socket):
    """A listening socket whose first `failures` accepts fail with EMFILE."""

    failures = 0
    attempts = 0

    def accept(self):
        type(self).attempts += 1
        if type(self).failures:
            type(self).failures -= 1
            raise emfile()
        return super().accept()


class AcceptPathSurvivesEmfile(unittest.TestCase):
    """A real asyncio server, the selector loop uvicorn uses without uvloop."""

    def test_server_keeps_accepting_without_spinning(self):
        FlakyListener.failures = 3
        FlakyListener.attempts = 0

        async def scenario():
            loop = asyncio.get_running_loop()
            install_fd_exhaustion_handler(loop, interval=3600)

            listener = FlakyListener(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.setblocking(False)
            port = listener.getsockname()[1]

            accepted = asyncio.Event()

            class Echo(asyncio.Protocol):
                def connection_made(self, transport):
                    accepted.set()
                    transport.write(b"ok")
                    transport.close()

            server = await loop.create_server(Echo, sock=listener)
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                await asyncio.wait_for(accepted.wait(), timeout=5)
                self.assertEqual(await reader.read(), b"ok")
                writer.close()
            finally:
                server.close()
                await server.wait_closed()

        # The loop pauses the listener this long after each EMFILE; shortened
        # so the test takes milliseconds rather than three seconds.
        with mock.patch.object(asyncio.constants, "ACCEPT_RETRY_DELAY", 0.02), \
                mock.patch.object(capacity, "logger") as logger:
            asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)

        # Three failures, one success and at most one empty read before the
        # accept buffer drained: a spinning accept loop would be thousands.
        self.assertLessEqual(FlakyListener.attempts, 6)
        self.assertGreaterEqual(FlakyListener.attempts, 4)
        # Three EMFILEs inside the interval: one line, not three tracebacks
        self.assertEqual(logger.error.call_count, 1)


class GatewayCeiling(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis(CHANNELS)
        # Per-user locks bind to the loop of the first contended acquire, and
        # every test here has its own loop.
        websocket_manager._locks.clear()
        websocket_manager.set_grpc_endpoint(ENDPOINT)
        websocket_manager.set_redis_manager(self.redis)

    async def asyncTearDown(self):
        websocket_manager.clients.clear()
        websocket_manager._locks.clear()
        websocket_manager.user_mapping = type(websocket_manager.user_mapping)()
        websocket_manager.redis_manager = None
        websocket_manager.max_sockets_per_user = MAX_SOCKETS_PER_USER
        websocket_manager.max_open_sockets = None
        websocket_manager._admitted.clear()
        websocket_manager._cap_log = RateLimitedLog(
            capacity.FD_LOG_INTERVAL_SECONDS
        )

    async def open_held(self, count):
        """`count` sockets connected and held open, as background handlers."""
        sockets = [ScriptedSocket() for _ in range(count)]
        tasks = [asyncio.create_task(run(s, timeout=5)) for s in sockets]
        for _ in range(50):
            if websocket_manager.open_sockets == count and len(
                websocket_manager.clients.get(USER, ())
            ) == count:
                break
            await asyncio.sleep(0.01)
        return sockets, tasks

    async def close_all(self, sockets, tasks):
        for s in sockets:
            await s.close()
        await asyncio.gather(*tasks)

    async def test_over_the_ceiling_closes_1013_and_registers_nothing(self):
        websocket_manager.max_open_sockets = 2
        held, tasks = await self.open_held(2)

        refused = ScriptedSocket()
        await run(refused)

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertEqual(len(websocket_manager.clients[USER]), 2)
        self.assertNotIn(refused, websocket_manager.clients[USER])
        self.assertEqual(websocket_manager.open_sockets, 2)
        await self.close_all(held, tasks)
        self.assertEqual(websocket_manager.open_sockets, 0)

    async def test_a_closed_socket_frees_its_place(self):
        websocket_manager.max_open_sockets = 1
        first = ScriptedSocket([client_disconnect()])
        await run(first)
        self.assertEqual(websocket_manager.open_sockets, 0)

        second, tasks = await self.open_held(1)
        self.assertIsNone(second[0].closed_with)
        self.assertIn(second[0], websocket_manager.clients[USER])
        await self.close_all(second, tasks)

    async def test_concurrent_handshakes_cannot_overshoot(self):
        websocket_manager.max_open_sockets = 3
        sockets = [ScriptedSocket() for _ in range(8)]
        tasks = [asyncio.create_task(run(s, timeout=5)) for s in sockets]
        for _ in range(50):
            await asyncio.sleep(0.01)
            refused = sum(s.closed_with == WS_1013_TRY_AGAIN_LATER for s in sockets)
            if refused == 5 and len(websocket_manager.clients.get(USER, ())) == 3:
                break

        self.assertEqual(
            sum(s.closed_with == WS_1013_TRY_AGAIN_LATER for s in sockets), 5
        )
        self.assertEqual(len(websocket_manager.clients[USER]), 3)
        self.assertEqual(websocket_manager.open_sockets, 3)
        await self.close_all([s for s in sockets if s.closed_with is None], tasks)

    async def test_refusals_at_the_ceiling_are_logged_once_per_interval(self):
        websocket_manager.max_open_sockets = 1
        held, tasks = await self.open_held(1)

        with mock.patch.object(manager_module, "logger") as logger:
            for _ in range(20):
                await run(ScriptedSocket())

        warned = [
            call
            for call in logger.warning.call_args_list
            if call.args and "ceiling" in call.args[0]
        ]
        self.assertEqual(len(warned), 1)
        self.assertEqual(warned[0].kwargs["ceiling"], 1)
        await self.close_all(held, tasks)

    async def test_per_user_refusal_gives_its_place_back(self):
        websocket_manager.max_open_sockets = 10
        websocket_manager.max_sockets_per_user = 1
        held, tasks = await self.open_held(1)

        refused = ScriptedSocket()
        await run(refused)

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertEqual(websocket_manager.open_sockets, 1)
        await self.close_all(held, tasks)

    async def test_connect_rate_refusal_gives_its_place_back(self):
        websocket_manager.max_open_sockets = 1
        with mock.patch.object(
            websocket_manager, "_connect_allowed", mock.AsyncMock(return_value=False)
        ):
            refused = ScriptedSocket()
            await run(refused)

        self.assertEqual(refused.closed_with, WS_1013_TRY_AGAIN_LATER)
        self.assertEqual(websocket_manager.open_sockets, 0)
        # The place really is free again
        held, tasks = await self.open_held(1)
        self.assertIsNone(held[0].closed_with)
        await self.close_all(held, tasks)

    async def test_an_error_while_registering_gives_its_place_back(self):
        websocket_manager.max_open_sockets = 1
        websocket_manager.set_redis_manager(FailingRedis(CHANNELS))

        with self.assertRaises(ConnectionError):
            await run(ScriptedSocket())

        self.assertEqual(websocket_manager.open_sockets, 0)
        self.assertNotIn(USER, websocket_manager.clients)

    async def test_cancellation_while_registering_gives_its_place_back(self):
        websocket_manager.max_open_sockets = 1
        entered = asyncio.Event()

        class StuckRedis(FakeRedis):
            async def get_user_channel_ids(self, user_id):
                entered.set()
                await asyncio.Event().wait()

        websocket_manager.set_redis_manager(StuckRedis(CHANNELS))
        task = asyncio.create_task(run(ScriptedSocket(), timeout=5))
        await asyncio.wait_for(entered.wait(), timeout=2)
        self.assertEqual(websocket_manager.open_sockets, 1)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertEqual(websocket_manager.open_sockets, 0)
        self.assertNotIn(USER, websocket_manager.clients)

    async def test_an_error_in_the_receive_loop_gives_its_place_back(self):
        websocket_manager.max_open_sockets = 1

        class BrokenSocket(ScriptedSocket):
            async def receive(self):
                raise RuntimeError("transport gone")

        with self.assertRaises(RuntimeError):
            await run(BrokenSocket())

        self.assertEqual(websocket_manager.open_sockets, 0)
        self.assertNotIn(USER, websocket_manager.clients)

    async def test_no_ceiling_by_default(self):
        held, tasks = await self.open_held(MAX_SOCKETS_PER_USER)
        self.assertTrue(all(s.closed_with is None for s in held))
        await self.close_all(held, tasks)


class StartupWiring(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        websocket_manager.max_open_sockets = None

    async def test_ceiling_and_handler_are_installed(self):
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()
        self.addCleanup(loop.set_exception_handler, previous)

        with mock.patch.object(setup_module, "fd_soft_limit", return_value=1024), \
                mock.patch.object(setup_module.settings, "MAX_OPEN_SOCKETS", 0):
            cap = setup_module.configure_fd_limits(loop)

        self.assertEqual(cap, 1024 - MIN_FD_RESERVE)
        self.assertEqual(websocket_manager.max_open_sockets, cap)
        self.assertIsNot(loop.get_exception_handler(), previous)

    async def test_startup_log_says_which_loop_reports_accept_emfile(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        # Stands in for uvloop's Loop, which is not an asyncio.BaseEventLoop
        foreign = mock.Mock(spec=asyncio.AbstractEventLoop)
        foreign.get_exception_handler.return_value = None

        with mock.patch.object(setup_module, "fd_soft_limit", return_value=65536),                 mock.patch.object(setup_module.settings, "MAX_OPEN_SOCKETS", 0),                 mock.patch.object(setup_module, "logger") as logger:
            setup_module.configure_fd_limits(loop)
            setup_module.configure_fd_limits(foreign)

        stdlib, other = (c.kwargs for c in logger.info.call_args_list)
        self.assertEqual(stdlib["ceiling"], 58983)
        self.assertEqual(stdlib["accept_emfile"], "logged")
        self.assertIn("ceiling only", other["accept_emfile"])

    async def test_a_configured_ceiling_too_close_to_the_limit_warns(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())

        with mock.patch.object(setup_module, "fd_soft_limit", return_value=1024), \
                mock.patch.object(setup_module.settings, "MAX_OPEN_SOCKETS", 1000), \
                mock.patch.object(setup_module, "logger") as logger:
            cap = setup_module.configure_fd_limits(loop)

        self.assertEqual(cap, 1000)
        logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
