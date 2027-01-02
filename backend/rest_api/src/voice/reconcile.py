"""Compare who we say is in each call with who LiveKit says is.

The roster is built from webhooks, and one lost to a Redis error is not sent
again: someone who left stayed in the list until the room emptied. LiveKit knows,
so every minute the two are compared and the difference goes through the same
roster and announcement code as a webhook. Check membership even when the two agree.
"""

from uuid import UUID

import structlog
from libs.db import Channel, ChannelMember
from sqlalchemy import column, select, values
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from src.core.config import settings
from src.voice.room_service import list_participants, list_rooms, remove_from_rooms
from src.voice.roster import voice_roster
from src.voice.service import VoiceService

logger = structlog.get_logger()


def _rain_id(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


async def _non_members(sessionmaker, participants: list[tuple[str, str]]) -> set[tuple[str, str]]:
    # Ask for an explicit yes/no per connection. A missing row is not a no.
    active = (
        values(column("room", Channel.id.type), column("identity", ChannelMember.user_id.type))
        .data(participants)
        .cte("active")
    )
    member = (
        select(ChannelMember.id)
        .join(Channel, Channel.id == ChannelMember.channel_id)
        .where(
            Channel.id == active.c.room,
            Channel.deleted_at.is_(None),
            ChannelMember.user_id == active.c.identity,
        )
        .exists()
    )
    async with sessionmaker() as db:
        rows = await db.execute(select(active.c.room, active.c.identity, member))
        pending = set(participants)
        denied = set()
        for room, identity, allowed in rows:
            pair = str(room), str(identity)
            pending.remove(pair)
            if not isinstance(allowed, bool):
                raise ValueError("Invalid voice membership")
            if not allowed:
                denied.add(pair)
        if pending:
            raise ValueError("Incomplete voice memberships")
        return denied


async def reconcile_rosters(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Returns how many entries were wrong."""
    if not settings.LIVEKIT_API_SECRET:
        return 0
    # Ours first. Whoever is in it and not in LiveKit's later answer has left;
    # read the other way round, that could be someone who joined in between.
    listed = await voice_roster.sessions()
    rooms = await list_rooms()
    if listed is None or rooms is None:
        return 0
    # Finish reading LiveKit before checking membership. Otherwise a member
    # joining both the guild and the call in between could be kicked.
    calls = {}
    for room in {*listed, *rooms}:
        if not _rain_id(room):
            continue
        present = await list_participants(room) if room in rooms else {}
        if present is not None:
            calls[room] = present

    participants = [(room, uid) for room, call in calls.items() for uid in call if _rain_id(uid)]
    try:
        denied = await _non_members(sessionmaker, participants) if participants else set()
    except Exception:
        # Nobody is removed or added unchecked. Who left can still be taken off
        logger.exception("Could not verify call memberships")
        denied = None

    for room, uid in denied or ():
        try:
            # Again: the removals before this one take time, and they may be back
            if not await _non_members(sessionmaker, [(room, uid)]):
                continue
            # Best effort. Only a leave webhook or a later absence confirms it.
            await remove_from_rooms([room], uid)
        except Exception:
            logger.exception("Could not disconnect non-member", room=room, user_id=uid)

    wrong = 0
    for room, present in calls.items():
        members = listed.get(room, {})
        # Each with the connection it is about, so a newer one always wins
        # A missed reconnect changes the connection, not who is in the call.
        # Update the SID silently so a late leave for the old one loses.
        if denied is not None:
            for user_id in members.keys() & present.keys():
                sid, started = present[user_id]
                old_sid, old_started = members[user_id]
                if (
                    sid != old_sid
                    and started > old_started
                    and _rain_id(user_id)
                    and (room, user_id) not in denied
                ):
                    await voice_roster.apply_change(
                        room, user_id, joined=True, sid=sid, joined_at_ms=started
                    )
                    wrong += 1

        changes = [
            (user_id, False, *connection)
            for user_id, connection in members.items()
            if user_id not in present
        ] + [
            (user_id, True, *connection)
            for user_id, connection in present.items()
            if denied is not None
            and user_id not in members
            and _rain_id(user_id)
            and (room, user_id) not in denied
        ]
        for user_id, joined, sid, joined_at_ms in changes:
            async with sessionmaker() as db:
                await VoiceService(db).apply_verified_change(
                    room=room,
                    user_id=user_id,
                    joined=joined,
                    sid=sid,
                    joined_at_ms=joined_at_ms,
                )
        wrong += len(changes)
    if wrong:
        logger.warning("Call rosters differed from LiveKit", entries=wrong)
    return wrong
