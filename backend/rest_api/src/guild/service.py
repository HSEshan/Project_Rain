import logging
from datetime import datetime, timezone

from fastapi import Depends, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from libs.db import (
    CALLABLE_CHANNEL_TYPES,
    Channel,
    ChannelMember,
    Guild,
    GuildBan,
    GuildInvite,
    GuildInviteLink,
    GuildMember,
    GuildMemberRole,
    User,
    outbox,
)
from src.auth.utils import CurrentUser
from src.database.core import get_db
from src.database.service import BaseService
from src.channel.repository import ChannelRepository
from src.demo.limits import refuse_demo_contact
from src.guild import audit
from src.guild.audit import AuditAction
from src.guild.permissions import GuildPermission, Standing, can_assign, outranks
from src.guild.repository import GuildRepository
from src.guild.schemas import (
    GuildBanResponse,
    GuildCreate,
    GuildInviteSummary,
    GuildMemberResponse,
    GuildResponse,
    GuildUpdate,
)
from src.media.images import ImageKind
from src.media.service import record_upload, store_image
from src.media.storage import delete_quietly
from src.realtime import events
from src.user.repository import UserRepository
from src.voice.room_service import close_rooms, remove_from_rooms
from src.utils.exceptions import (
    AlreadyExistsException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)

logger = logging.getLogger(__name__)


class GuildService(BaseService):

    async def create_guild(
        self, user: CurrentUser, guild: GuildCreate
    ) -> GuildResponse:
        async with self.db.begin():
            new_guild = await GuildRepository.create_guild(self.db, guild, user)
            guild_id = str(new_guild.id)
            # Creating a guild also makes the creator a member of `general-text`
            # and `general-voice`. Their socket connected before those channels
            # existed, so the gateway is not subscribed to them for this user:
            # a message sent to the new channel would be stored and never arrive. This is the same seam guild *join* has always used.
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=user.id,
                    text=f"Created {new_guild.name}",
                    guild_id=guild_id,
                )
            )
        return GuildResponse.seen_by(
            Standing(GuildMemberRole.ADMIN, is_owner=True), new_guild
        )

    async def get_user_guilds(self, user: CurrentUser) -> list[GuildResponse]:
        guilds = await GuildRepository.get_user_guilds(self.db, user.id)
        return [GuildResponse.seen_by(standing, guild) for guild, standing in guilds]

    async def get_guild_by_id(self, guild_id: str) -> Guild:
        guild = await self.db.execute(
            select(Guild)
            .where(Guild.id == guild_id)
            .execution_options(populate_existing=True)
        )
        result = guild.scalar_one_or_none()
        if not result:
            raise NotFoundException(f"Guild with id {guild_id} not found")
        return result

    async def get_guild_for_user(
        self, user: CurrentUser, guild_id: str
    ) -> GuildResponse:
        found = await GuildRepository.get_user_guilds(self.db, user.id, guild_id)
        if not found:
            raise NotFoundException("You are not a member of this guild")
        guild, standing = found[0]
        return GuildResponse.seen_by(standing, guild)

    async def get_user_guild_invites(
        self, user: CurrentUser
    ) -> list[GuildInviteSummary]:
        """Invites waiting for this user.

        Without this the only way to learn about an invite is the realtime
        event, which a reload throws away — an invite sent while you were
        offline would never be seen.
        """
        # Outer join on the inviter: the column is nullable, and an inner join
        # would silently hide every invite that predates it.
        inviter = aliased(User)
        result = await self.db.execute(
            select(
                GuildInvite.invite_id,
                GuildInvite.guild_id,
                Guild.name,
                GuildInvite.inviter_id,
                inviter.username,
                GuildInvite.expires_at,
            )
            .join(Guild, Guild.id == GuildInvite.guild_id)
            .outerjoin(inviter, inviter.id == GuildInvite.inviter_id)
            .where(
                GuildInvite.user_id == user.id,
                GuildInvite.expires_at > datetime.now(timezone.utc),
            )
        )
        return [
            GuildInviteSummary(
                invite_id=str(invite_id),
                guild_id=str(guild_id),
                guild_name=guild_name,
                inviter_id=str(inviter_id) if inviter_id else None,
                inviter_username=inviter_username,
                expires_at=expires_at,
            )
            for (
                invite_id,
                guild_id,
                guild_name,
                inviter_id,
                inviter_username,
                expires_at,
            ) in result.all()
        ]

    async def create_guild_invite(
        self,
        user: CurrentUser,
        guild_id: str,
        user_to_invite: str | None = None,
        username: str | None = None,
    ) -> GuildInvite:
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            # Inside the block, not before it: `AsyncSession` autobegins, so an
            # earlier query makes `begin()` raise (see AGENTS.md)
            if username:
                user_to_invite = await self._user_id_for_username(username)
            if str(user_to_invite) == str(user.id):
                raise AlreadyExistsException("You are already a member of this guild")

            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.INVITE
            )
            invited = await UserRepository.get_user_by_id(self.db, user_to_invite)
            refuse_demo_contact(user.email, invited.email)
            guild = await self.get_guild_by_id(guild_id)

            existing_member = await self.db.execute(
                select(GuildMember).where(
                    GuildMember.guild_id == guild_id,
                    GuildMember.user_id == user_to_invite,
                )
            )
            if existing_member.scalar_one_or_none():
                raise AlreadyExistsException("User is already a member of this guild")

            if await GuildRepository.is_banned(self.db, guild_id, user_to_invite):
                raise ForbiddenException("That user is banned from this guild")

            # (guild_id, user_id) is the invite primary key — one open invite per user
            existing_invite = await self.db.execute(
                select(GuildInvite).where(
                    GuildInvite.guild_id == guild_id,
                    GuildInvite.user_id == user_to_invite,
                )
            )
            previous = existing_invite.scalar_one_or_none()
            if previous:
                if previous.expires_at > datetime.now(timezone.utc):
                    raise AlreadyExistsException("User already has an invite to this guild")
                await self.db.delete(previous)
                await self.db.flush()

            invite = GuildInvite(
                guild_id=guild_id,
                user_id=user_to_invite,
                inviter_id=user.id,
            )
            self.db.add(invite)
            await self.db.flush()
            await self.db.refresh(invite)
            guild_name = guild.name
            await outbox.add(
                self.db,
                events.guild_invite_received(
                    invite_id=invite.invite_id,
                    guild_id=guild_id,
                    guild_name=guild_name,
                    from_user_id=user.id,
                    from_username=user.name,
                    to_user_id=user_to_invite,
                )
            )
        return invite

    async def _user_id_for_username(self, username: str) -> str:
        """Callers must already hold the transaction — see `create_guild_invite`."""
        result = await self.db.execute(
            select(User.id).where(User.username == username)
        )
        user_id = result.scalar_one_or_none()
        if not user_id:
            raise NotFoundException(f"No user named {username}")
        return str(user_id)

    async def accept_guild_invite(
        self, user: CurrentUser, invite_id: str
    ) -> GuildMemberResponse:
        async with self.db.begin():
            # A kick can revoke the invite while we wait for the guild lock.
            guild_id = await self.db.scalar(
                select(GuildInvite.guild_id).where(GuildInvite.invite_id == invite_id)
            )
            if guild_id is None:
                raise NotFoundException("Invite not found")
            await GuildRepository.lock_guild(self.db, guild_id)

            invite = await self.db.execute(
                select(GuildInvite).where(GuildInvite.invite_id == invite_id)
            )
            result = invite.scalar_one_or_none()
            if not result:
                raise NotFoundException("Invite not found")

            if result.expires_at < datetime.now(timezone.utc):
                raise NotFoundException("Invite has expired")

            if str(result.user_id) != str(user.id):
                logger.info(f"result.user_id: {result.user_id}, user.id: {user.id}")
                raise ForbiddenException("You are not the recipient of this invite")

            existing_member = await self.db.execute(
                select(GuildMember).where(
                    GuildMember.guild_id == result.guild_id,
                    GuildMember.user_id == user.id,
                )
            )
            if existing_member.scalar_one_or_none():
                raise AlreadyExistsException("You are already a member of this guild")

            guild_id = str(result.guild_id)
            # Also consumes the invite, which is single use
            guild_member = await GuildRepository.join_guild(
                self.db, guild_id, user.id
            )
            others = await self._member_ids(guild_id, excluding=user.id)
            # The joiner is now a member of every channel in the guild
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=user.id,
                    text="You joined a guild",
                    guild_id=guild_id,
                )
            )
            await self._publish_guild_updated(
                user.id, guild_id, others, f"{user.name} joined"
            )
        return GuildMemberResponse.of(guild_member, below_me=False)

    async def decline_guild_invite(self, user: CurrentUser, invite_id: str) -> bool:
        """Refuse an invite.

        Deliberately allowed for an expired invite too: the recipient's list is
        filtered by expiry, but a row they can see and cannot dismiss would be
        the worse outcome if the two ever disagree.
        """
        async with self.db.begin():
            invite = await self.db.execute(
                select(GuildInvite).where(GuildInvite.invite_id == invite_id)
            )
            result = invite.scalar_one_or_none()
            if not result:
                raise NotFoundException("Invite not found")

            if str(result.user_id) != str(user.id):
                raise ForbiddenException("You are not the recipient of this invite")

            guild = await self.get_guild_by_id(result.guild_id)
            guild_id, guild_name = str(result.guild_id), guild.name
            await self.db.delete(result)
            # Nothing about membership changed, so no `channels_changed` here — this
            # only tells the user's other sockets to drop the row from their list.
            await outbox.add(
                self.db,
                events.guild_invite_removed(
                    invite_id=invite_id,
                    guild_id=guild_id,
                    guild_name=guild_name,
                    user_id=user.id,
                )
            )
        return True

    async def remove_guild_member(
        self,
        user: CurrentUser,
        guild_id: str,
        member_id: str | None = None,
        ban: bool = False,
        *,
        username: str | None = None,
    ) -> bool:
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            actor = await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.KICK
            )
            if username is not None:
                member_id = await self._user_id_for_username(username)
            if member_id is None:
                raise BadRequestException("Provide a member ID or username")
            target = await GuildRepository.get_standing(self.db, guild_id, member_id)
            if target is None:
                if not ban:
                    raise NotFoundException("Member not found")
                # Not in the guild (left, kicked, or never joined): ban anyway,
                # or anyone could dodge a ban by leaving and come back through
                # any live invite link. There is no standing to outrank, so
                # `KICK` alone decides; no channels or rooms to take them out of.
                # An id that is no account answers the same 204 and writes
                # nothing: anyone can make a guild and hold `KICK`, so a 404
                # here would tell them which user ids exist.
                exists = await self.db.execute(
                    select(User.id).where(User.id == member_id)
                )
                if exists.scalar_one_or_none() is None:
                    return True
                await self._revoke_links(guild_id, member_id)
            else:
                if not outranks(actor, target):
                    raise ForbiddenException(
                        "You can only remove people below you in this guild"
                    )
                rooms = await self._voice_rooms(guild_id)
                await self._drop_member(guild_id, member_id)
                remaining = await self._member_ids(guild_id)
            # Banning someone already banned changes nothing, so it records nothing
            if not ban:
                audit.record(
                    self.db, guild_id, user, AuditAction.MEMBER_KICKED, member_id
                )
            elif await self._ban(guild_id, member_id, banned_by=user.id):
                audit.record(
                    self.db, guild_id, user, AuditAction.MEMBER_BANNED, member_id
                )
            removed = await self.db.execute(
                delete(GuildInvite).where(
                    GuildInvite.guild_id == guild_id,
                    GuildInvite.inviter_id == member_id,
                    GuildInvite.expires_at > datetime.now(timezone.utc),
                ).returning(GuildInvite.invite_id, GuildInvite.user_id)
            )
            invites = removed.all()
            if invites:
                guild_name = (await self.get_guild_by_id(guild_id)).name
                await outbox.add(
                    self.db,
                    *(
                        events.guild_invite_removed(
                            invite_id=str(invite_id),
                            guild_id=guild_id,
                            guild_name=guild_name,
                            user_id=str(recipient),
                            canceled_by=str(user.id),
                        )
                        for invite_id, recipient in invites
                    ),
                )
            if target is None:
                return True
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=member_id,
                    text=f"You were {'banned' if ban else 'removed'} from a guild",
                    guild_id=guild_id,
                )
            )
            await self._publish_guild_updated(
                user.id, guild_id, remaining, "A member was removed"
            )
        await remove_from_rooms(rooms, member_id)
        return True

    async def _ban(self, guild_id: str, user_id: str, banned_by: str) -> bool:
        """Record a ban. False if they were already banned, which changes nothing.

        Select-then-insert rather than a dialect upsert, so the service tests'
        SQLite runs the same code. The insert is in a savepoint, so two
        moderators banning the same person at the same instant both succeed:
        the second one's primary-key collision rolls back only the savepoint.
        Callers hold the transaction.
        """
        added = False
        existing = await self.db.execute(
            select(GuildBan.user_id).where(
                GuildBan.guild_id == guild_id, GuildBan.user_id == user_id
            )
        )
        if existing.scalar_one_or_none() is None:
            try:
                async with self.db.begin_nested():
                    self.db.add(
                        GuildBan(guild_id=guild_id, user_id=user_id, banned_by=banned_by)
                    )
                added = True
            except IntegrityError:
                pass  # banned by someone else a moment ago: the ban stands
        # An open invite would only fail when accepted
        await self.db.execute(
            delete(GuildInvite).where(
                GuildInvite.guild_id == guild_id,
                GuildInvite.user_id == user_id,
            )
        )
        return added

    async def list_bans(
        self, user: CurrentUser, guild_id: str
    ) -> list[GuildBanResponse]:
        async with self.db.begin():
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.KICK
            )
            rows = await self.db.execute(
                select(GuildBan.user_id, User.username, GuildBan.created_at)
                .join(User, User.id == GuildBan.user_id)
                .where(GuildBan.guild_id == guild_id)
                .order_by(GuildBan.created_at.desc())
            )
            return [
                GuildBanResponse(
                    user_id=str(user_id), username=username, created_at=created_at
                )
                for user_id, username, created_at in rows.all()
            ]

    async def remove_ban(
        self, user: CurrentUser, guild_id: str, banned_id: str
    ) -> None:
        """Lets them back in by invite. Does not bring them back.

        The rank rule applies to whoever placed the ban: you may lift your own,
        or one placed by someone below you, so a moderator cannot undo the
        owner's or an admin's ban. Once its author has left the guild (or their
        account is gone) there is no standing to outrank, and `KICK` decides.
        """
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            actor = await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.KICK
            )
            ban = await self.db.execute(
                select(GuildBan.banned_by).where(
                    GuildBan.guild_id == guild_id, GuildBan.user_id == banned_id
                )
            )
            ban = ban.one_or_none()
            if ban is None:
                raise NotFoundException("That user is not banned")
            banned_by = ban.banned_by
            if banned_by is not None and str(banned_by) != str(user.id):
                author = await GuildRepository.get_standing(
                    self.db, guild_id, str(banned_by)
                )
                if author is not None and not outranks(actor, author):
                    raise ForbiddenException(
                        "You can only lift bans placed by people below you in this guild"
                    )
            result = await self.db.execute(
                delete(GuildBan)
                .where(GuildBan.guild_id == guild_id, GuildBan.user_id == banned_id)
                .returning(GuildBan.user_id)
            )
            if result.first() is None:
                raise NotFoundException("That user is not banned")
            audit.record(self.db, guild_id, user, AuditAction.BAN_LIFTED, banned_id)

    async def leave_guild(self, user: CurrentUser, guild_id: str) -> None:
        """Leave by your own choice.

        Not `remove_guild_member`, whose rank rule refuses acting on yourself. The
        owner cannot leave: a guild is not left behind with nobody at the top, so
        it has to be given away or deleted first.
        """
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            standing = await GuildRepository.get_standing(self.db, guild_id, user.id)
            if standing is None:
                raise NotFoundException("You are not a member of this guild")
            if standing.is_owner:
                raise ForbiddenException(
                    "Transfer the guild or delete it before you leave"
                )
            rooms = await self._voice_rooms(guild_id)
            await self._drop_member(guild_id, user.id)
            remaining = await self._member_ids(guild_id)
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=user.id,
                    text="You left a guild",
                    guild_id=guild_id,
                )
            )
            await self._publish_guild_updated(
                user.id, guild_id, remaining, f"{user.name} left"
            )
        await remove_from_rooms(rooms, str(user.id))

    async def transfer_ownership(
        self, user: CurrentUser, guild_id: str, new_owner_id: str
    ) -> GuildResponse:
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.TRANSFER_OWNERSHIP
            )
            if str(new_owner_id) == str(user.id):
                raise BadRequestException("You already own this guild")
            member = await self.db.execute(
                select(GuildMember).where(
                    GuildMember.guild_id == guild_id,
                    GuildMember.user_id == new_owner_id,
                ).execution_options(populate_existing=True)
            )
            member = member.scalar_one_or_none()
            if not member:
                raise NotFoundException("Member not found")

            guild = await self.get_guild_by_id(guild_id)
            guild.owner_id = new_owner_id
            # The owner always holds the admin row, see `permissions.py`. The old
            # owner's row already says admin, so they simply stay one.
            member.role = GuildMemberRole.ADMIN
            audit.record(
                self.db, guild_id, user, AuditAction.OWNERSHIP_TRANSFERRED, new_owner_id
            )
            await self.db.flush()
            await self.db.refresh(guild)
            members = await self._member_ids(guild_id)
            await self._publish_guild_updated(
                user.id, guild_id, members, f"{guild.name} has a new owner"
            )
        return GuildResponse.seen_by(Standing(GuildMemberRole.ADMIN), guild)

    async def _voice_rooms(self, guild_id: str) -> list[str]:
        """Callers must already hold the transaction. Room id is the channel id."""
        return self._rooms_of(
            await GuildRepository.get_guild_channels(self.db, guild_id)
        )

    @staticmethod
    def _rooms_of(channels: list[Channel]) -> list[str]:
        return [
            str(channel.id)
            for channel in channels
            if channel.type in CALLABLE_CHANNEL_TYPES
        ]

    async def _revoke_links(self, guild_id: str, member_id: str) -> None:
        await self.db.execute(
            delete(GuildInviteLink).where(
                GuildInviteLink.guild_id == guild_id,
                GuildInviteLink.creator_id == member_id,
            )
        )

    async def _drop_member(self, guild_id: str, member_id: str) -> None:
        # A kicked member could otherwise rejoin with a link they kept.
        await self._revoke_links(guild_id, member_id)
        await self.db.execute(
            delete(ChannelMember).where(
                ChannelMember.user_id == member_id,
                ChannelMember.channel_id.in_(
                    select(Channel.id).where(Channel.guild_id == guild_id)
                ),
            )
        )
        await self.db.execute(
            delete(GuildMember).where(
                GuildMember.guild_id == guild_id, GuildMember.user_id == member_id
            )
        )

    async def update_guild(
        self, user: CurrentUser, guild_id: str, update: GuildUpdate
    ) -> GuildResponse:
        """Apply only what the body named, see `GuildUpdate`."""
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            standing = await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.MANAGE_GUILD
            )
            guild = await self.get_guild_by_id(guild_id)
            if "name" in update.model_fields_set and update.name != guild.name:
                audit.record(
                    self.db,
                    guild_id,
                    user,
                    AuditAction.GUILD_RENAMED,
                    details={"from": guild.name, "to": update.name},
                )
                guild.name = update.name
            if (
                "description" in update.model_fields_set
                and update.description != guild.description
            ):
                audit.record(self.db, guild_id, user, AuditAction.DESCRIPTION_CHANGED)
                guild.description = update.description
            await self.db.flush()
            await self.db.refresh(guild)
            members = await self._member_ids(guild_id)
            await self._publish_guild_updated(
                user.id, guild_id, members, f"{guild.name} was updated"
            )
        return GuildResponse.seen_by(standing, guild)

    async def delete_guild(self, user: CurrentUser, guild_id: str) -> None:
        """Remove the guild and everything under it.

        Invites and member rows go by cascade. Channels do not: `channels` has
        no cascade from `guilds`, so they are deleted here first, or this fails
        on the foreign key.
        """
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.DELETE_GUILD
            )
            guild = await self.get_guild_by_id(guild_id)
            name, icon_key = guild.name, guild.icon_key
            members = await self._member_ids(guild_id)
            channels = await ChannelRepository.lock_guild_channels(self.db, guild_id)
            rooms = self._rooms_of(channels)
            await ChannelRepository.delete_channels(
                self.db, [channel.id for channel in channels]
            )
            await self.db.delete(guild)
            # Membership changed for every one of them, the owner included: their
            # sockets are still mapped to channels that no longer exist.
            await outbox.add(
                self.db,
                *(
                    events.channels_changed(
                        actor_id=user.id,
                        to_user_id=member_id,
                        text=f"{name} was deleted",
                        guild_id=guild_id,
                    )
                    for member_id in members
                ),
            )
        await delete_quietly([icon_key])
        await close_rooms(rooms)

    async def update_member_role(
        self,
        user: CurrentUser,
        guild_id: str,
        member_id: str,
        role: GuildMemberRole,
    ) -> GuildMemberResponse:
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            actor = await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.MANAGE_ROLES
            )
            target = await GuildRepository.get_standing(self.db, guild_id, member_id)
            if target is None:
                raise NotFoundException("Member not found")
            if not can_assign(actor, target, role):
                raise ForbiddenException(
                    "You can only change the role of people below you in this guild"
                )

            member = await self.db.execute(
                select(GuildMember).where(
                    GuildMember.guild_id == guild_id, GuildMember.user_id == member_id
                )
            )
            member = member.scalar_one()
            if member.role != role:
                audit.record(
                    self.db,
                    guild_id,
                    user,
                    AuditAction.ROLE_CHANGED,
                    member_id,
                    {"from": member.role.value, "to": role.value},
                )
            member.role = role
            await self.db.flush()
            members = await self._member_ids(guild_id)
            await self._publish_guild_updated(
                user.id, guild_id, members, "A member's role changed"
            )
        return GuildMemberResponse.of(
            member, below_me=outranks(actor, Standing(member.role))
        )

    async def _member_ids(
        self, guild_id: str, excluding: str | None = None
    ) -> list[str]:
        """Callers must already hold the transaction."""
        result = await self.db.execute(
            select(GuildMember.user_id).where(GuildMember.guild_id == guild_id)
        )
        return [
            str(member_id)
            for member_id in result.scalars()
            if str(member_id) != str(excluding)
        ]

    async def _publish_guild_updated(
        self, actor_id: str, guild_id: str, member_ids: list[str], text: str
    ) -> None:
        """Callers must already hold the transaction."""
        await outbox.add(
            self.db,
            *(
                events.guild_updated(
                    actor_id=actor_id,
                    to_user_id=member_id,
                    guild_id=guild_id,
                    text=text,
                )
                for member_id in member_ids
            ),
        )

    async def set_icon(
        self, user: CurrentUser, guild_id: str, upload: UploadFile
    ) -> GuildResponse:
        """Replace the icon. Stored first, old object deleted after the commit.

        Checked before the upload is processed, so a non-admin cannot make the
        server decode an image it is only going to refuse to keep.
        """
        async with self.db.begin():
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.MANAGE_GUILD
            )
        key, _ = await store_image(upload, ImageKind.ICON, f"guild-icons/{guild_id}")
        return await self._swap_icon(user, guild_id, key)

    async def clear_icon(self, user: CurrentUser, guild_id: str) -> GuildResponse:
        return await self._swap_icon(user, guild_id, None)

    async def _swap_icon(
        self, user: CurrentUser, guild_id: str, key: str | None
    ) -> GuildResponse:
        async with record_upload(self.db, key):
            await GuildRepository.lock_member_guild(self.db, guild_id)
            # Checked again inside the transaction that writes: the admin may
            # have been demoted while the image was being processed.
            standing = await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.MANAGE_GUILD
            )
            guild = await self.get_guild_by_id(guild_id)
            old_key, guild.icon_key = guild.icon_key, key
            if key or old_key:
                audit.record(
                    self.db,
                    guild_id,
                    user,
                    AuditAction.ICON_CHANGED if key else AuditAction.ICON_REMOVED,
                )
            members = await self._member_ids(guild_id)
            # The same refetch a rename triggers. The icon URL changes with every
            # upload (keys are write-once), so a client that re-reads its guilds
            # cannot be served the old picture from cache.
            await self._publish_guild_updated(
                user.id,
                guild_id,
                members,
                "The guild icon changed" if key else "The guild icon was removed",
            )
        await delete_quietly([old_key])
        return GuildResponse.seen_by(standing, guild)

    async def get_guild_members(
        self, user: CurrentUser, guild_id: str
    ) -> list[GuildMemberResponse]:
        result = await self.db.execute(
            select(GuildMember, Guild.owner_id)
            .join(Guild, Guild.id == GuildMember.guild_id)
            .where(GuildMember.guild_id == guild_id)
        )
        members = [
            (member, Standing(member.role, is_owner=member.user_id == owner_id))
            for member, owner_id in result
        ]
        viewer = next(
            (standing for member, standing in members if str(member.user_id) == str(user.id)),
            None,
        )
        if viewer is None:
            raise NotFoundException("You are not a member of this guild")
        return [
            GuildMemberResponse.of(member, below_me=outranks(viewer, standing))
            for member, standing in members
        ]

    async def get_guild_channels(self, guild_id: str) -> list[Channel]:
        guild_channels = await GuildRepository.get_guild_channels(self.db, guild_id)
        return guild_channels


def get_guild_service(db: AsyncSession = Depends(get_db)):
    return GuildService(db)
