import asyncio
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from src.jobs import runner


class JobsRunner(unittest.IsolatedAsyncioTestCase):
    async def test_failure_is_logged_and_retried_on_schedule(self):
        factory = MagicMock()
        run = AsyncMock(side_effect=[RuntimeError("failed"), 1])
        job = runner.Job("retry", timedelta(seconds=17), run)
        # Stop after the second run, without advancing a real clock.
        with (
            patch.object(runner, "FIRST_RUN_AFTER", timedelta()),
            patch.object(runner, "logger") as log,
            patch.object(
                asyncio, "sleep", side_effect=[None, None, asyncio.CancelledError]
            ) as sleep,
            self.assertRaises(asyncio.CancelledError),
        ):
            await runner._every(job, factory)
        log.exception.assert_called_once()
        self.assertEqual(log.exception.call_args.kwargs["job"], "retry")
        self.assertEqual(run.await_count, 2)
        self.assertEqual([c.args[0] for c in sleep.await_args_list], [0, 17, 17])

    async def test_other_job_continues_until_runner_is_cancelled(self):
        started = asyncio.Event()
        finished = asyncio.Event()
        fail = AsyncMock(side_effect=RuntimeError("failed"))

        async def healthy(factory):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

        interval = timedelta(hours=1)
        jobs = (runner.Job("bad", interval, fail), runner.Job("good", interval, healthy))
        with patch.object(runner, "FIRST_RUN_AFTER", timedelta()), patch.object(runner, "logger"):
            task = asyncio.create_task(runner.run_jobs(MagicMock(), jobs))
            try:
                # Bound the test if a regression prevents the second job starting.
                await asyncio.wait_for(started.wait(), timeout=1)
                fail.assert_awaited_once()
                self.assertFalse(finished.is_set())
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertTrue(finished.is_set())

    async def test_sweep_stops_at_first_short_batch(self):
        with patch.object(runner, "MediaService") as service:
            first = MagicMock(next_after="last", sweep_orphans=AsyncMock(return_value=0))
            final = MagicMock(next_after=None, sweep_orphans=AsyncMock(return_value=1))
            service.side_effect = [first, final]
            total = await runner.sweep_orphaned_attachments(MagicMock())
        self.assertEqual(total, 1)
        first.sweep_orphans.assert_awaited_once_with(None)
        final.sweep_orphans.assert_awaited_once_with("last")
