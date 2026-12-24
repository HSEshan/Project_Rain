"""What happens to a session while it is being renewed, against real Postgres.

A renewal holds its row lock while a second request starts, then commits. If the
second is a sign-out, whatever the renewal added must be revoked too, or the
session outlives its sign-out. If it is another tab renewing with the token
before, it must be served, not taken for a thief. SQLite has no row locks, so the
unit tests cannot show either.

Also that a sign-out Redis has forgotten is put back on the revocation list.

Runs inside the rest_api container, driven by `smoke.py`.
"""

import asyncio
import json
import sys

from libs.db import RefreshToken, User, generate_timestamp
from libs.rediskeys import RediKeys
from sqlalchemy import func, select, text
from src.auth.revocations import relist_ended_sessions
from src.auth.service import AuthService
from src.auth.utils import hash_refresh_token
from src.database.core import AsyncSessionLocal
from src.realtime.publisher import realtime_publisher

ctx = json.loads(sys.argv[1])
ok = True


async def sign_in() -> str:
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == ctx["email"]))
        return (await AuthService(db).issue_session(user)).refresh_token


async def live_after(request: str, spent_first: bool) -> int:
    """How many live tokens the session has once a renewal, and the `AuthService`
    method that waited for it, are done."""
    presented = token = await sign_in()
    if spent_first:
        # The second request holds a token that has already been renewed
        async with AsyncSessionLocal() as db:
            token = (await AuthService(db).rotate_session(token)).refresh_token

    async with AsyncSessionLocal() as renewal, AsyncSessionLocal() as second:
        service = AuthService(renewal)
        row = await service._locked_by_hash(hash_refresh_token(token))
        family = row.family_id
        row.revoked_at = generate_timestamp()
        service._add_refresh_token(row.user_id, family, row.expires_at)
        await renewal.flush()

        pid = await second.scalar(text("SELECT pg_backend_pid()"))
        waiting = asyncio.create_task(getattr(AuthService(second), request)(presented))
        async with asyncio.timeout(10), AsyncSessionLocal() as watch:
            while not await watch.scalar(
                text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pid}
            ):
                await asyncio.sleep(0.01)
        await renewal.commit()
        await asyncio.gather(waiting, return_exceptions=True)

    async with AsyncSessionLocal() as db:
        return await db.scalar(
            select(func.count())
            .select_from(RefreshToken)
            .where(
                RefreshToken.family_id == family, RefreshToken.revoked_at.is_(None)
            )
        )


async def relisted() -> bool:
    """Whether a signed-out session comes back to a list that has lost it."""
    token = await sign_in()
    async with AsyncSessionLocal() as db:
        family = await db.scalar(
            select(RefreshToken.family_id).where(
                RefreshToken.token_hash == hash_refresh_token(token)
            )
        )
        await db.commit()
        await AuthService(db).revoke_session(token)
    key = RediKeys.revoked_session(str(family))
    redis = realtime_publisher.redis
    listed = await redis.delete(key)
    await relist_ended_sessions(AsyncSessionLocal)
    return listed == 1 and 0 < await redis.ttl(key) <= 3660


def report(name: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  PASS  {name}" if passed else f"  FAIL  {name} {detail}")


async def main() -> None:
    for name, request, spent_first, expected in (
        ("signing out during a renewal ends the renewed session", "revoke_session", False, 0),
        ("and so does signing out with an already renewed token", "revoke_session", True, 0),
        ("another tab renewing meanwhile is served, not signed out", "rotate_session", True, 1),
    ):
        live = await live_after(request, spent_first)
        report(name, live == expected, f"({live} live)")

    await realtime_publisher.connect()
    report("a sign-out Redis has forgotten is put back on the list", await relisted())
    await realtime_publisher.disconnect()


asyncio.run(main())
sys.exit(0 if ok else 1)
