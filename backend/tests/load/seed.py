"""Load-test accounts on a running rest_api, created straight in the database.

Runs **inside the rest_api container** (it uses the app's settings, models and
token signer), reading this file on stdin:

    docker exec -i <rest_api> python - seed 2000 20   < seed.py   # users, room size
    docker exec -i <rest_api> python - tokens 2000    < seed.py   # JSON on stdout
    docker exec -i <rest_api> python - cleanup        < seed.py

Why not register through the API: registration is rate limited per address,
which is the point of it, and a load test from one machine would spend the
whole run being refused. These accounts hold an unusable password hash, so
nothing can sign in as them; they exist only behind the tokens minted here.

Everything is named `loadtest_*`, and `cleanup` removes exactly that: the users,
their guilds, channels, memberships, messages and any refresh tokens. A test
user is matched on the name prefix *and* the `@loadtest.invalid` email, which
registration refuses, and a test room on its prefix, its "load test"
description and a test-user owner. So a real user or guild that happens to be
called "loadtester" is never touched (in SQL LIKE, `_` matches any character).
"""

import asyncio
import json
import sys
from datetime import timedelta
from uuid import uuid4

from redis.asyncio import Redis
from sqlalchemy import delete, select

from libs.db import (
    Channel,
    ChannelMember,
    ChannelType,
    Guild,
    GuildMember,
    GuildMemberRole,
    GuildMemberStatus,
    Message,
    User,
)
from libs.db.models.session import RefreshToken
from libs.db.session import create_engine, create_session_factory
from libs.rediskeys import RediKeys
from src.auth.utils import create_access_token
from src.core.config import settings
from src.realtime.publisher import REDIS_CONNECT_TIMEOUT_SECONDS, REDIS_SOCKET_TIMEOUT_SECONDS
from src.utils.hashing import DUMMY_PASSWORD_HASH

PREFIX = "loadtest_"
DOMAIN = "loadtest.invalid"


ROOM_DESCRIPTION = "load test"


def username(i: int) -> str:
    return f"{PREFIX}{i:05d}"


def is_test_user():
    """Prefix and the reserved email domain; `autoescape` keeps `_` literal."""
    return User.username.startswith(PREFIX, autoescape=True) & User.email.endswith(
        f"@{DOMAIN}", autoescape=True
    )


def is_test_room():
    return (
        Guild.name.startswith(PREFIX, autoescape=True)
        & (Guild.description == ROOM_DESCRIPTION)
        & Guild.owner_id.in_(select(User.id).where(is_test_user()))
    )


async def seed(factory, count: int, room: int) -> None:
    async with factory() as db, db.begin():
        existing = set(
            (
                await db.execute(select(User.username).where(is_test_user()))
            ).scalars()
        )
        users = []
        for i in range(count):
            name = username(i)
            if name in existing:
                continue
            users.append(User(username=name, email=f"{name}@{DOMAIN}", password_hash=DUMMY_PASSWORD_HASH))
        db.add_all(users)
        await db.flush()

        rows = (
            await db.execute(
                select(User.id, User.username)
                .where(is_test_user())
                .order_by(User.username)
            )
        ).all()
        have_rooms = (
            await db.execute(select(Guild.name).where(is_test_room()))
        ).scalars()
        have_rooms = set(have_rooms)

        for start in range(0, len(rows), room):
            name = f"{PREFIX}room_{start // room:04d}"
            if name in have_rooms:
                continue
            members = rows[start : start + room]
            guild = Guild(name=name, description=ROOM_DESCRIPTION, owner_id=members[0].id)
            db.add(guild)
            await db.flush()
            channel = Channel(name="general-text", type=ChannelType.GUILD_TEXT, guild_id=guild.id)
            db.add(channel)
            await db.flush()
            for m in members:
                db.add(
                    GuildMember(
                        guild_id=guild.id,
                        user_id=m.id,
                        status=GuildMemberStatus.ACTIVE,
                        role=GuildMemberRole.MEMBER,
                    )
                )
                db.add(ChannelMember.joining(channel.id, m.id))
    print(f"seeded: {len(rows)} users, rooms of {room}", file=sys.stderr)


async def tokens(factory, count: int) -> None:
    async with factory() as db:
        rows = (
            await db.execute(
                select(User.id, User.username, User.email, ChannelMember.channel_id)
                .join(ChannelMember, ChannelMember.user_id == User.id)
                .where(is_test_user())
                .order_by(User.username)
                .limit(count)
            )
        ).all()
    out = []
    for r in rows:
        token = await create_access_token(
            str(r.id),
            r.email,
            r.username,
            expires_delta=timedelta(minutes=55),
            session_id=str(uuid4()),
        )
        out.append({"id": str(r.id), "channel": str(r.channel_id), "token": token.access_token})
    json.dump(out, sys.stdout)


# Keys per DEL, so clearing thousands of accounts never blocks Redis for long
REDIS_DELETE_CHUNK = 500


async def delete_load_keys(redis, user_ids, channel_ids, chunk_size: int = REDIS_DELETE_CHUNK) -> None:
    """Delete the routing and voice keys of exactly these users and channels.

    Built from the ids rather than scanned for: a pattern could match a real
    account's keys, and these four are all the app stores per user or channel.
    """
    keys = [
        build(str(item))
        for ids, builders in (
            (user_ids, (RediKeys.user_grpc_endpoint, RediKeys.user_channels)),
            (channel_ids, (RediKeys.channel_grpc_endpoints, RediKeys.channel_voice_members)),
        )
        for item in ids
        for build in builders
    ]
    for start in range(0, len(keys), chunk_size):
        await redis.delete(*keys[start : start + chunk_size])


async def cleanup(factory) -> None:
    async with factory() as db, db.begin():
        user_ids = select(User.id).where(is_test_user())
        guild_ids = select(Guild.id).where(is_test_room())
        channel_ids = select(Channel.id).where(Channel.guild_id.in_(guild_ids))
        n_msg = (await db.execute(delete(Message).where(Message.channel_id.in_(channel_ids)))).rowcount
        await db.execute(delete(ChannelMember).where(ChannelMember.channel_id.in_(channel_ids)))
        removed_channels = (await db.scalars(
            delete(Channel).where(Channel.id.in_(channel_ids)).returning(Channel.id)
        )).all()
        await db.execute(delete(GuildMember).where(GuildMember.guild_id.in_(guild_ids)))
        n_guild = (await db.execute(delete(Guild).where(Guild.id.in_(guild_ids)))).rowcount
        await db.execute(delete(RefreshToken).where(RefreshToken.user_id.in_(user_ids)))
        removed_users = (await db.scalars(
            delete(User).where(User.id.in_(user_ids)).returning(User.id)
        )).all()
    n_user = len(removed_users)
    print(f"removed: {n_user} users, {n_guild} rooms, {n_msg} messages", file=sys.stderr)

    # Only clear routes once the database can no longer roll back the deletes.
    try:
        async with Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
        ) as redis:
            await delete_load_keys(redis, removed_users, removed_channels)
    except Exception as exc:
        print(f"WARNING: database cleanup committed but Redis cleanup failed: {exc}", file=sys.stderr)


async def main() -> None:
    engine = create_engine(settings.ASYNC_DB_URL)
    factory = create_session_factory(engine)
    cmd = sys.argv[1]
    try:
        if cmd == "seed":
            await seed(factory, int(sys.argv[2]), int(sys.argv[3]))
        elif cmd == "tokens":
            await tokens(factory, int(sys.argv[2]))
        elif cmd == "cleanup":
            await cleanup(factory)
        else:
            raise SystemExit(f"unknown command {cmd}")
    finally:
        await engine.dispose()


# True as well when piped to `python -`, which is how this is run
if __name__ == "__main__":
    asyncio.run(main())
