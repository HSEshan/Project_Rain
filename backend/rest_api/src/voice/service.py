import asyncio

import structlog
from fastapi import Depends, HTTPException, status
from libs.db import CALLABLE_CHANNEL_TYPES, Channel, ChannelMember, User, outbox
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.utils import CurrentUser
from src.channel.repository import ChannelRepository
from src.core.config import settings
from src.database.core import get_db
from src.database.service import BaseService
from src.realtime import events
from src.realtime.publisher import realtime_publisher
from src.utils.exceptions import (
    ForbiddenException,
    NotFoundException,
    ServiceUnavailableException,
)
from src.voice.room_service import remove_from_rooms
from src.voice.roster import voice_roster
from src.voice.schemas import VoiceJoinResponse, VoiceParticipants
from src.voice.tokens import create_join_token

logger = structlog.get_logger()

# One retry for the membership check on a `participant_joined` webhook. A
# Postgres blip (a connection dropped by a restart, a pool timeout) there would
# otherwise leave a real member in the SFU room but off the roster, with no
# VOICE_STATE for anyone else. Short, because LiveKit's notifier is a single
# serialized queue and every later event waits behind this one.
MEMBERSHIP_RETRY_DELAY_SECONDS = 0.2


class VoiceService(BaseService):
    """Joining a voice channel, and reacting to what the SFU reports.

    This service hands out a token and reads the roster. It does not write the
    roster: LiveKit does, through `handle_participant_change`. No audio passes
    through rest_api, the gateway or Redis: the client talks to LiveKit
    directly once it has the token. Only presence uses our event pipeline,
    because people who are *not* in the room still need to see who is.
    """

    async def join(self, user: CurrentUser, channel_id: str) -> VoiceJoinResponse:
        if not settings.LIVEKIT_API_SECRET:
            raise ServiceUnavailableException(
                "Voice is not configured on this server (LIVEKIT_API_SECRET is unset)"
            )

        channel = await self._get_voice_channel(user, channel_id)

        # Room id is the channel id. There is no mapping table on purpose: the
        # channel already carries the membership that authorises the join, and
        # a second identifier would only be a thing to keep in sync.
        room = str(channel.id)
        token = create_join_token(
            api_key=settings.LIVEKIT_API_KEY,
            api_secret=settings.LIVEKIT_API_SECRET,
            room=room,
            user_id=str(user.id),
            username=user.name,
        )

        # Deliberately no roster write here. A token is not a connection: the
        # client may never reach the SFU, and adding them now is exactly how
        # ghosts got into the list. The `participant_joined` webhook adds them
        # once they are actually in the room.
        return VoiceJoinResponse(
            room=room,
            token=token,
            url_path=settings.LIVEKIT_PUBLIC_PATH,
            identity=str(user.id),
            participants=await voice_roster.members(room) or [],
        )

    async def participants(self, user: CurrentUser, channel_id: str) -> VoiceParticipants:
        channel = await self._get_voice_channel(user, channel_id)
        room = str(channel.id)
        members = await voice_roster.members(room)
        if members is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Can't see who is in this call right now",
            )
        return VoiceParticipants(channel_id=room, participants=members)

    async def handle_participant_change(
        self,
        *,
        room: str,
        user_id: str,
        joined: bool,
        sid: str | None = None,
        joined_at_ms: int = 0,
    ) -> None:
        """A LiveKit `participant_joined` / `participant_left` webhook.

        The room name is the channel id and the participant identity is the
        user id, both set when the token was minted, so nothing has to be
        looked up to route this — only the username, for the event text.

        A join is checked against `ChannelMember` before it reaches the roster.
        LiveKit cannot revoke a join token, so someone kicked, banned or gone
        from a group DM can connect again with the token they already hold
        (`room_service.py`). That connection is the only thing that tells us,
        so it is where they are removed: they are disconnected again, and
        neither the roster nor anyone else hears that they joined.
        """
        if joined:
            is_member = await self._is_member_with_retry(room, user_id)
            if is_member is None:
                # Fail closed: an unverified join never reaches the roster, so a
                # kicked or banned user cannot ride a database outage onto it.
                # Nor are they removed from the room, since they may well be a
                # member; their next join (or a reconnect) is checked again.
                logger.error(
                    "Could not verify voice membership, not adding to roster",
                    room=room,
                    user_id=user_id,
                )
                return

        if joined and not is_member:
            logger.warning(
                "Non-member joined a voice room, removing them",
                room=room,
                user_id=user_id,
            )
            await remove_from_rooms([room], user_id)
            return

        await self.apply_verified_change(
            room, user_id, joined=joined, sid=sid, joined_at_ms=joined_at_ms
        )

    async def apply_verified_change(
        self, room: str, user_id: str, *, joined: bool, sid: str | None, joined_at_ms: int
    ) -> None:
        """Joins have passed either the webhook check or the reconcile batch check."""
        if not await voice_roster.apply_change(
            room, user_id, joined=joined, sid=sid, joined_at_ms=joined_at_ms
        ):
            return

        await self._announce(room, [user_id], joined=joined)
        logger.info("Voice participant change", room=room, user_id=user_id, joined=joined)

    async def handle_room_started(self, *, room: str) -> None:
        """LiveKit created the room, so it holds nobody.

        Anything still in our set predates this room and is stale — a ghost
        left by a browser that died before webhooks existed. Clearing it here
        means a stale roster heals itself the next time anyone joins.
        """
        stale = await voice_roster.clear(room)
        if not stale:
            return

        logger.warning("Cleared stale voice roster", room=room, members=len(stale))
        await self._announce(room, stale, joined=False)

    async def handle_room_finished(self, *, room: str) -> None:
        await self._announce(room, await voice_roster.clear(room), joined=False)

    async def _announce(self, room: str, members: list[str], *, joined: bool) -> None:
        """Through the outbox for its order: a leave must not overtake the join."""
        if not members:
            return
        names = await self._usernames(members)
        changes = [
            events.voice_state_changed(
                actor_id=user_id,
                actor_username=names.get(user_id, "Someone"),
                channel_id=room,
                joined=joined,
            )
            for user_id in members
        ]
        try:
            await self.db.rollback()  # ends the reads above
            async with self.db.begin():
                await outbox.add(self.db, *changes)
        except (SQLAlchemyError, OSError):
            # The roster, in Redis, has changed already, so somebody must hear
            logger.exception("Call change not saved, sending it directly", room=room)
            await realtime_publisher.publish(*changes)

    async def _is_member_with_retry(self, channel_id: str, user_id: str) -> bool | None:
        """`_is_member`, tried twice. None when the database never answered.

        The session is rolled back between attempts: after a failed statement it
        is unusable until then, and the rollback also hands a dead connection
        back so the retry checks out a fresh one.
        """
        for attempt in (1, 2):
            try:
                return await self._is_member(channel_id, user_id)
            except SQLAlchemyError as exc:
                try:
                    await self.db.rollback()
                except SQLAlchemyError:
                    pass
                logger.warning(
                    "Voice membership check failed",
                    room=channel_id,
                    user_id=user_id,
                    attempt=attempt,
                    error=type(exc).__name__,
                )
                if attempt == 1:
                    await asyncio.sleep(MEMBERSHIP_RETRY_DELAY_SECONDS)
        return None

    async def _is_member(self, channel_id: str, user_id: str) -> bool:
        result = await self.db.execute(
            select(ChannelMember.id)
            .where(
                ChannelMember.channel_id == channel_id,
                ChannelMember.user_id == user_id,
            )
            .limit(1)
        )
        return result.first() is not None

    async def _usernames(self, user_ids: list[str]) -> dict[str, str]:
        """The name for the event text, never a reason to drop the event.

        It runs after the roster has already changed, so raising here would
        leave the user on (or off) the roster with no VOICE_STATE for anyone
        else. The name is cosmetic (clients route on `user_id` and render
        names from their own user cache), so a failed lookup falls back.
        """
        try:
            result = await self.db.execute(
                select(User.username, User.id).where(User.id.in_(user_ids))
            )
            return {str(uid): name for name, uid in result}
        except SQLAlchemyError as exc:
            try:
                await self.db.rollback()
            except SQLAlchemyError:
                pass
            logger.warning(
                "Voice username lookup failed, announcing without it",
                members=len(user_ids),
                error=type(exc).__name__,
            )
            return {}

    async def _get_voice_channel(self, user: CurrentUser, channel_id: str) -> Channel:
        # 404 rather than 403 when they are not a member: whether the channel
        # exists is itself privileged
        await ChannelRepository.check_channel_member(self.db, user.id, channel_id)

        result = await self.db.execute(
            select(Channel).where(Channel.id == channel_id, Channel.deleted_at.is_(None))
        )
        channel = result.scalar_one_or_none()
        if not channel:
            raise NotFoundException("Channel not found")
        if channel.type not in CALLABLE_CHANNEL_TYPES:
            # Guild *text* channels are the only exclusion. DMs and group DMs
            # became callable on 2026-08-25 and needed no protocol change at
            # all: the room id is still the channel id, the membership that
            # authorises the join is still `ChannelMember`, and presence still
            # rides the same channel-addressed VOICE_STATE event. The single
            # difference is upstairs, in the UI: a guild voice channel is a
            # place you walk into, and a DM call is something that starts and
            # has to be announced to the other side.
            raise ForbiddenException("This channel is not a voice channel")
        return channel


def get_voice_service(db: AsyncSession = Depends(get_db)):
    return VoiceService(db)
