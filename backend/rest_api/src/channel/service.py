from fastapi import Depends
from libs.db import (
    MAX_GROUP_DM_MEMBERS,
    Channel,
    ChannelMember,
    ChannelType,
    GuildMember,
    User,
)
from libs.db import conversations, outbox
from libs.db.conversations import ReadState
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.utils import CurrentUser
from src.channel.repository import ChannelRepository
from src.channel.schemas import (
    ChannelMemberResponse,
    ChannelMembers,
    GroupDMCreate,
    GroupDMMemberAdd,
    GroupDMUpdate,
    GuildChannelCreate,
    MarkRead,
)
from src.database.core import get_db
from src.database.service import BaseService
from src.friendship.repository import FriendshipRepository
from src.guild import audit
from src.guild.audit import AuditAction
from src.guild.permissions import GuildPermission
from src.guild.repository import GuildRepository
from src.realtime import events
from src.voice.room_service import close_rooms, remove_from_rooms
from src.utils.exceptions import (
    AlreadyExistsException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)


class ChannelService(BaseService):
    async def create_guild_channel(
        self, user: CurrentUser, guild_id: str, channel_create: GuildChannelCreate
    ) -> Channel:
        async with self.db.begin():
            await GuildRepository.lock_member_guild(self.db, guild_id)
            await GuildRepository.require_permission(
                self.db, guild_id, user.id, GuildPermission.MANAGE_CHANNELS
            )

            new_channel = Channel(
                name=channel_create.name,
                type=channel_create.type,
                guild_id=guild_id,
                description=channel_create.description,
            )
            self.db.add(new_channel)
            await self.db.flush()
            await self.db.refresh(new_channel)

            # Every guild member gets membership of the new channel
            guild_member_ids = await self.db.execute(
                select(GuildMember.user_id).where(GuildMember.guild_id == guild_id)
            )
            member_ids = [str(member_id) for member_id in guild_member_ids.scalars()]
            self.db.add_all(
                [
                    ChannelMember.joining(new_channel.id, member_id)
                    for member_id in member_ids
                ]
            )
            await self.db.flush()
            channel_id = str(new_channel.id)
            audit.record(
                self.db,
                guild_id,
                user,
                AuditAction.CHANNEL_CREATED,
                details={"channel": new_channel.name},
            )
            # Every member's channel list just changed
            await outbox.add(
                self.db,
                *(
                    events.channels_changed(
                        actor_id=user.id,
                        to_user_id=member_id,
                        text=f"New channel: {new_channel.name}",
                        guild_id=guild_id,
                        channel_id=channel_id,
                    )
                    for member_id in member_ids
                ),
            )
        return new_channel

    async def delete_guild_channel(
        self, user: CurrentUser, channel_id: str
    ) -> None:
        """Delete a guild channel and its messages.

        Guild channels only. A DM has no one with the standing to delete it for
        the other person, and a group DM ends when its last member leaves.
        """
        async with self.db.begin():
            # Resolve only the lock key. The channel may disappear while we wait.
            result = await self.db.execute(
                select(Channel.guild_id).where(Channel.id == channel_id)
            )
            row = result.one_or_none()
            if row is None or row.guild_id is None:
                # An outsider gets one answer whether the channel is missing, a
                # DM or a guild's: which channels exist is for their members.
                await ChannelRepository.check_channel_member(
                    self.db, user.id, channel_id
                )
                raise ForbiddenException("Only guild channels can be deleted")
            guild_id = str(row.guild_id)
            try:
                await GuildRepository.lock_guild(self.db, guild_id)
            except NotFoundException:
                raise NotFoundException("Channel not found") from None
            channel = await ChannelRepository.lock_channel(
                self.db, channel_id, "Channel not found"
            )
            if str(channel.guild_id) != guild_id:
                raise NotFoundException("Channel not found")
            name = channel.name

            try:
                await GuildRepository.require_permission(
                    self.db, guild_id, user.id, GuildPermission.MANAGE_CHANNELS
                )
            except NotFoundException:
                raise NotFoundException(
                    "You are not a member of this channel"
                ) from None
            members = await self.db.execute(
                select(ChannelMember.user_id).where(
                    ChannelMember.channel_id == channel_id
                )
            )
            member_ids = [str(member_id) for member_id in members.scalars()]
            await ChannelRepository.delete_channels(self.db, [channel_id])
            audit.record(
                self.db,
                guild_id,
                user,
                AuditAction.CHANNEL_DELETED,
                details={"channel": name},
            )
            await outbox.add(
                self.db,
                *(
                    events.channels_changed(
                        actor_id=user.id,
                        to_user_id=member_id,
                        text=f"#{name} was deleted",
                        guild_id=guild_id,
                        channel_id=channel_id,
                    )
                    for member_id in member_ids
                ),
            )
        await close_rooms([channel_id])

    async def get_channel_by_id(self, user: CurrentUser, channel_id: str) -> Channel:
        channel = await self.db.execute(
            select(Channel)
            .join(ChannelMember, ChannelMember.channel_id == Channel.id)
            .where(Channel.id == channel_id, ChannelMember.user_id == user.id)
        )
        result = channel.scalar_one_or_none()
        if not result:
            raise NotFoundException("You are not a member of this channel")
        return result

    async def get_user_channels(self, user: CurrentUser) -> list[Channel]:
        return await conversations.get_user_channels(self.db, user.id)

    async def get_read_states(self, user: CurrentUser) -> list[ReadState]:
        rows = await conversations.get_read_states(self.db, str(user.id))
        return [ReadState(**row) for row in rows]

    async def mark_read(
        self, user: CurrentUser, channel_id: str, body: MarkRead
    ) -> ReadState:
        async with self.db.begin():
            last_read_seq = await ChannelRepository.mark_read(
                self.db, str(user.id), channel_id, up_to_seq=body.seq
            )
            if last_read_seq is None:
                raise NotFoundException("You are not a member of this channel")
            # Counted, not assumed zero: the position can be behind messages
            # that already exist, and those are still unread.
            unread = await ChannelRepository.count_unread(
                self.db, str(user.id), channel_id, last_read_seq
            )
            await outbox.add(
                self.db,
                events.read_state_updated(
                    user_id=str(user.id), channel_id=channel_id, last_read_seq=last_read_seq
                )
            )
        return ReadState(
            channel_id=channel_id, last_read_seq=last_read_seq, unread_count=unread
        )

    async def get_channel_participants(
        self, user: CurrentUser, channel_ids: list[str]
    ) -> dict[str, list[str]]:
        return await conversations.get_channel_participants(
            self.db, user.id, channel_ids
        )

    # ------------------------------------------------------------------
    # Group DMs
    #
    # A group DM is a channel with a mutable member list and no guild behind
    # it, which means no roles and no moderation. The only brake on who ends up
    # in one is that **you can only add your own friends** — the same rule at
    # creation and at every later add. Without it a group DM is an unsolicited
    # room anyone can pull a stranger into, and there is no moderator to remove
    # them.
    # ------------------------------------------------------------------

    async def create_group_dm(
        self, user: CurrentUser, group_create: GroupDMCreate
    ) -> Channel:
        member_ids = [str(user_id) for user_id in group_create.user_ids]
        if str(user.id) in member_ids:
            raise BadRequestException("You are already in the group")

        async with self.db.begin():
            if not await FriendshipRepository.all_friends(self.db, user.id, member_ids):
                raise ForbiddenException("You can only add your friends to a group")

            channel = Channel(
                type=ChannelType.GROUP_DM,
                name=group_create.name,
                owner_id=str(user.id),
            )
            self.db.add(channel)
            await self.db.flush()
            await self.db.refresh(channel)

            # The creator first, so they are the longest-standing member and
            # inherit nothing when they leave: the next oldest does.
            self.db.add_all(
                [
                    ChannelMember.joining(channel.id, member_id)
                    for member_id in [str(user.id)] + member_ids
                ]
            )
            await self.db.flush()
            channel_id = str(channel.id)
            channel_name = channel.name
            await outbox.add(
                self.db,
                # The creator's other tabs gained the channel too
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=user.id,
                    text=f"You created {channel_name or 'a group'}",
                    channel_id=channel_id,
                ),
                *(
                    events.channels_changed(
                        actor_id=user.id,
                        to_user_id=member_id,
                        text=f"{user.name} added you to {channel_name or 'a group'}",
                        channel_id=channel_id,
                    )
                    for member_id in member_ids
                ),
            )
        return channel

    async def add_group_dm_member(
        self, user: CurrentUser, channel_id: str, member_add: GroupDMMemberAdd
    ) -> ChannelMembers:
        new_member_id = str(member_add.user_id)

        async with self.db.begin():
            channel = await self._require_group_dm(user, channel_id, lock=True)
            await self._require_friend(user.id, new_member_id)

            existing = await ChannelRepository.get_channel_member_ids(
                self.db, channel_id
            )
            if new_member_id in existing:
                raise AlreadyExistsException("They are already in this group")
            if len(existing) >= MAX_GROUP_DM_MEMBERS:
                raise BadRequestException(
                    f"A group can hold {MAX_GROUP_DM_MEMBERS} people"
                )

            await ChannelRepository.add_user_to_channel(
                self.db, channel_id, new_member_id
            )
            channel_name = channel.name
            added_username = await self._username(new_member_id)
            # The new member's own membership changed, so their channel list and the
            # gateway's routing for them are both stale. The people already in the
            # channel only need its member list again.
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=new_member_id,
                    text=f"{user.name} added you to {channel_name or 'a group'}",
                    channel_id=channel_id,
                )
            )
            await self._notify_members(
                actor=user,
                channel_id=channel_id,
                text=f"{user.name} added {added_username}",
                exclude={new_member_id},
            )
        return await self.get_channel_members(user, channel_id)

    async def leave_group_dm(self, user: CurrentUser, channel_id: str) -> None:
        """Leaving is the only way out; nobody can remove anybody else.

        That is deliberate. A group DM has no roles, so any "remove" power
        would be held equally by everyone in the room, and the first argument
        would end with people ejecting each other.
        """
        async with self.db.begin():
            channel = await self._require_group_dm(user, channel_id, lock=True)
            await ChannelRepository.remove_user_from_channel(
                self.db, channel_id, str(user.id)
            )
            remaining = await ChannelRepository.get_channel_member_ids(
                self.db, channel_id
            )
            emptied = not remaining
            if emptied:
                # Nobody can ever reach this channel again, and its messages
                # are unreachable with it. Leaving the rows behind would be an
                # unbounded, permanently orphaned table.
                await ChannelRepository.delete_channels(self.db, [channel_id])
            else:
                await self._reassign_owner_if_needed(channel, remaining)
            await outbox.add(
                self.db,
                events.channels_changed(
                    actor_id=user.id,
                    to_user_id=str(user.id),
                    text="You left the group",
                    channel_id=channel_id,
                )
            )
            if not emptied:
                await self._notify_members(
                    actor=user,
                    channel_id=channel_id,
                    text=f"{user.name} left the group",
                )

        await remove_from_rooms([channel_id], str(user.id))

    async def update_group_dm(
        self, user: CurrentUser, channel_id: str, update: GroupDMUpdate
    ) -> Channel:
        async with self.db.begin():
            channel = await self._require_group_dm(user, channel_id)
            # Any member may rename it, the way Discord does: there is no
            # hierarchy here, and the owner only exists to inherit the room.
            channel.name = (update.name or "").strip() or None
            await self.db.flush()
            await self.db.refresh(channel)
            channel_name = channel.name
            await self._notify_members(
                actor=user,
                channel_id=channel_id,
                text=f"{user.name} renamed the group to {channel_name}"
                if channel_name
                else f"{user.name} cleared the group name",
            )
        return channel

    async def get_channel_members(
        self, user: CurrentUser, channel_id: str
    ) -> ChannelMembers:
        """The full member list, including the caller.

        `get_channel_participants` deliberately excludes the caller because it
        exists to title a DM. A group DM needs the real roster.
        """
        await ChannelRepository.check_channel_member(self.db, user.id, channel_id)
        channel = await self._get_channel(channel_id)
        members = await ChannelRepository.get_channel_members_with_usernames(
            self.db, channel_id
        )
        owner_id = str(channel.owner_id) if channel.owner_id else None
        return ChannelMembers(
            channel_id=str(channel_id),
            members=[
                ChannelMemberResponse(
                    user_id=user_id,
                    username=username,
                    is_owner=user_id == owner_id,
                )
                for user_id, username in members
            ],
        )

    async def _require_group_dm(
        self, user: CurrentUser, channel_id: str, *, lock: bool = False
    ) -> Channel:
        if lock:
            channel = await ChannelRepository.lock_channel(
                self.db, channel_id, "You are not a member of this channel"
            )
        await ChannelRepository.check_channel_member(self.db, user.id, channel_id)
        if not lock:
            channel = await self._get_channel(channel_id)
        # A group DM never belongs to a guild. Checked as well as the type so
        # that a guild channel which somehow carries the type (one created
        # before GuildChannelCreate refused it) cannot be managed through these
        # routes, which have no notion of guild permissions.
        if channel.type != ChannelType.GROUP_DM or channel.guild_id is not None:
            raise ForbiddenException("This channel is not a group DM")
        return channel

    async def _get_channel(self, channel_id: str) -> Channel:
        result = await self.db.execute(select(Channel).where(Channel.id == channel_id))
        channel = result.scalar_one_or_none()
        if not channel:
            raise NotFoundException("Channel not found")
        return channel

    async def _require_friend(
        self,
        actor_id: str,
        user_id: str,
        message: str = "You can only add your friends to a group",
    ) -> None:
        if str(actor_id) == str(user_id):
            raise BadRequestException("You cannot add yourself")
        friendship = await FriendshipRepository.get_friendship_by_user_ids(
            self.db, actor_id, user_id
        )
        if not friendship:
            raise ForbiddenException(message)

    async def _reassign_owner_if_needed(
        self, channel: Channel, remaining: list[str]
    ) -> None:
        """Hand the room to the longest-standing member still in it.

        An owner who has left is worse than no owner: the row still names them,
        so a later read attributes the group to someone who cannot see it.
        """
        if channel.owner_id and str(channel.owner_id) in remaining:
            return
        channel.owner_id = remaining[0]
        await self.db.flush()

    async def _notify_members(
        self,
        *,
        actor: CurrentUser,
        channel_id: str,
        text: str,
        exclude: set[str] | None = None,
    ) -> None:
        """Tell everyone still in the channel that its roster or name moved.

        The actor included, for their other tabs; the tab that made the change
        refetches the same roster a second time, which changes nothing.
        Callers must already hold the transaction.
        """
        skip = exclude or set()
        member_ids = await ChannelRepository.get_channel_member_ids(self.db, channel_id)
        await outbox.add(
            self.db,
            *(
                events.group_dm_updated(
                    actor_id=actor.id,
                    to_user_id=member_id,
                    channel_id=channel_id,
                    text=text,
                )
                for member_id in member_ids
                if member_id not in skip
            ),
        )

    async def _username(self, user_id: str) -> str:
        result = await self.db.execute(select(User.username).where(User.id == user_id))
        return result.scalar_one_or_none() or "Someone"


def get_channel_service(db: AsyncSession = Depends(get_db)):
    return ChannelService(db)
