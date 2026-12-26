import asyncio
import unittest

from src.core.metrics import serve_metrics


class MetricsTests(unittest.IsolatedAsyncioTestCase):
    async def test_reports_the_sockets_held_now(self):
        held = 3
        server = await serve_metrics(0, lambda: held)
        self.addCleanup(server.close)
        port = server.sockets[0].getsockname()[1]

        async def read() -> str:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /metrics HTTP/1.1\r\nHost: gateway\r\n\r\n")
            answer = (await reader.read()).decode()
            writer.close()
            return answer

        self.assertIn("rain_gateway_open_sockets 3\n", await read())
        held = 5
        self.assertIn("rain_gateway_open_sockets 5\n", await read())


if __name__ == "__main__":
    unittest.main()
