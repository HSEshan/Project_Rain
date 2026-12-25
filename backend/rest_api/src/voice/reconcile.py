"""Compare who we say is in each call with who LiveKit says is.

The roster is built from webhooks, and one lost to a Redis error is not sent
again: someone who left stayed in the list until the room emptied. LiveKit knows,
so every minute the two are compared and the difference goes through the same
door as a webhook, membership check and announcement included.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from src.core.config import settings
from src.voice.room_service import list_participants, list_rooms
from src.voice.roster import voice_roster
from src.voice.service import VoiceService

logger = structlog.get_logger()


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
    wrong = 0
    for room in {*listed, *rooms}:
        present = await list_participants(room) if room in rooms else {}
        if present is None:
            continue
        members = listed.get(room, {})
        # Each with the connection it is about, so a newer one always wins
        changes = [
            (user_id, False, *connection)
            for user_id, connection in members.items()
            if user_id not in present
        ] + [
            (user_id, True, *connection)
            for user_id, connection in present.items()
            if user_id not in members
        ]
        for user_id, joined, sid, joined_at_ms in changes:
            async with sessionmaker() as db:
                await VoiceService(db).handle_participant_change(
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
