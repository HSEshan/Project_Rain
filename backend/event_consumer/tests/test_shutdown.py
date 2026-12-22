import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402


class Shutdown(unittest.IsolatedAsyncioTestCase):
    async def test_unregister_failure_still_closes_redis(self):
        manager = AsyncMock()
        manager.unregister_consumer.side_effect = ConnectionError("offline")
        with patch.object(main, "RedisManager", return_value=manager), patch.object(
            main.RedisStreamConsumer, "heartbeat_loop", new_callable=AsyncMock
        ), patch.object(main.RedisStreamConsumer, "consume_loop", new_callable=AsyncMock):
            with self.assertRaises(ConnectionError):
                await main.main()
        manager.disconnect.assert_awaited_once()
