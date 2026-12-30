"""Periodic housekeeping, run by the worker (`src/worker.py`).

A plain loop per job rather than a job queue: there are a few jobs, all
idempotent, and all safe to run from several processes at once (the ones that
delete claim their rows with `SKIP LOCKED`).

A job that fails is logged and tried again next interval, and the loop itself
only ends when it is cancelled.
"""

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from src.auth.revocations import relist_ended_sessions
from src.channel.purge import purge_deleted
from src.guild.audit import purge_audit_log
from src.media.service import MediaService
from src.message.purge import purge_tombstones
from src.voice.reconcile import reconcile_rosters

logger = structlog.get_logger()

# Leave startup (migrations, the demo seed) to finish before the first run
FIRST_RUN_AFTER = timedelta(minutes=1)


@dataclass(frozen=True)
class Job:
    name: str
    every: timedelta
    run: Callable[[async_sessionmaker[AsyncSession]], Awaitable[int]]


async def sweep_orphaned_attachments(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> int:
    total = 0
    after = None
    while True:
        async with sessionmaker() as db:
            service = MediaService(db)
            total += await service.sweep_orphans(after)
            # Advance past failures too. Retry them on the next hourly run.
            after = service.next_after
        if after is None:
            return total


JOBS = (
    Job("reconcile_call_rosters", timedelta(minutes=1), reconcile_rosters),
    Job("relist_ended_sessions", timedelta(minutes=1), relist_ended_sessions),
    Job("purge_tombstones", timedelta(hours=1), purge_tombstones),
    Job("purge_deleted", timedelta(hours=1), purge_deleted),
    Job("purge_audit_log", timedelta(hours=1), purge_audit_log),
    Job("sweep_orphaned_attachments", timedelta(hours=1), sweep_orphaned_attachments),
)


async def run_jobs(
    sessionmaker: async_sessionmaker[AsyncSession], jobs: tuple[Job, ...] = JOBS
) -> None:
    """Run every job on its interval until cancelled."""
    async with asyncio.TaskGroup() as group:
        for job in jobs:
            group.create_task(_every(job, sessionmaker))


async def _every(job: Job, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    # Jittered, so replicas started together do not all run each job at once
    first = FIRST_RUN_AFTER.total_seconds()
    await asyncio.sleep(first + random.uniform(0, first))
    while True:
        try:
            await job.run(sessionmaker)
        except Exception:
            logger.exception("Job failed, retrying next interval", job=job.name)
        await asyncio.sleep(job.every.total_seconds())
