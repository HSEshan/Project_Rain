from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from libs.db import Channel, ChannelMember, ChannelType, Message, User, generate_timestamp
from src.channel.schemas import DMChannelCreate
from src.utils.exceptions import NotFoundException


class ChannelRepository:

    @staticmethod
    async def lock_channel(db: AsyncSession, channel_id: str, missing: str) -> Channel:
        result = await db.execute(
            select(Channel)
            .where(Channel.id == channel_id, Channel.deleted_at.is_(None))
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        channel = result.scalar_one_or_none()
        if channel is None:
            raise NotFoundException(missing)
        return channel

    @staticmethod
    async def lock_guild_channels(db: AsyncSession, guild_id: str) -> list[Channel]:
        # Guild deletion holds the guild first. Match other multi-channel writers.
        result = await db.execute(
            select(Channel)
            .where(Channel.guild_id == guild_id, Channel.deleted_at.is_(None))
            .order_by(Channel.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        return list(result.scalars())

    @staticmethod
    async def delete_channels(db: AsyncSession, channel_ids: list[str]) -> None:
        """Take channels away from everyone, now. Their messages stay until the
        purge (`src/channel/purge.py`).

        What hides them is having no members: every read, send and call checks
        for a membership. Only a lookup that does not needs `deleted_at`.
        """
        if not channel_ids:
            return
        await db.execute(
            delete(ChannelMember).where(ChannelMember.channel_id.in_(channel_ids))
        )
        await db.execute(
            update(Channel)
            .where(Channel.id.in_(channel_ids))
            .values(deleted_at=generate_timestamp())
        )

    @staticmethod
    async def erase_channels(db: AsyncSession, channel_ids: list[str]) -> None:
        """Remove channels for good, with everything that points at them. For
        the demo reset, whose channels are small and nobody's to miss.

        Memberships go by cascade. Messages do not, on purpose, so they go
        first. Attachments need nothing here: their foreign key sets null, and
        the media sweep collects them like any other unclaimed upload.
        """
        if not channel_ids:
            return
        # Channels before messages, the order the purges lock them in
        await db.execute(
            select(Channel.id)
            .where(Channel.id.in_(channel_ids))
            .order_by(Channel.id)
            .with_for_update()
        )
        await db.execute(delete(Message).where(Message.channel_id.in_(channel_ids)))
        await db.execute(delete(Channel).where(Channel.id.in_(channel_ids)))

    @staticmethod
    async def create_dm_channel(
        db: AsyncSession, channel_create: DMChannelCreate
    ) -> Channel:
        new_channel = Channel(
            type=ChannelType.DM,
        )
        db.add(new_channel)
        await db.flush()
        await db.refresh(new_channel)

        await ChannelRepository.add_user_to_channel(
            db, new_channel.id, channel_create.user_id
        )

        await ChannelRepository.add_user_to_channel(
            db, new_channel.id, channel_create.user_id2
        )

        return new_channel

    @staticmethod
    async def add_user_to_channel(
        db: AsyncSession, channel_id: str, user_id: str
    ) -> ChannelMember:
        channel_member = ChannelMember.joining(channel_id, user_id)
        db.add(channel_member)
        await db.flush()
        await db.refresh(channel_member)
        return channel_member

    @staticmethod
    async def check_channel_member(
        db: AsyncSession, user_id: str, channel_id: str
    ) -> ChannelMember:
        channel_member = await db.execute(
            select(ChannelMember).where(
                ChannelMember.user_id == user_id, ChannelMember.channel_id == channel_id
            )
        )
        result = channel_member.scalar_one_or_none()
        if not result:
            raise NotFoundException("You are not a member of this channel")
        return result

    @staticmethod
    async def remove_user_from_channel(
        db: AsyncSession, channel_id: str, user_id: str
    ) -> None:
        member = await db.execute(
            select(ChannelMember).where(
                ChannelMember.channel_id == channel_id,
                ChannelMember.user_id == user_id,
            )
        )
        row = member.scalar_one_or_none()
        if row:
            await db.delete(row)
            await db.flush()

    @staticmethod
    async def get_channel_member_ids(db: AsyncSession, channel_id: str) -> list[str]:
        """Everyone in the channel, oldest membership first.

        The order is what decides who inherits a group DM when its owner
        leaves, so it is not incidental.
        """
        members = await db.execute(
            select(ChannelMember.user_id)
            .where(ChannelMember.channel_id == channel_id)
            .order_by(ChannelMember.joined_at)
        )
        return [str(user_id) for user_id in members.scalars().all()]

    @staticmethod
    async def get_channel_members_with_usernames(
        db: AsyncSession, channel_id: str
    ) -> list[tuple[str, str]]:
        """(user_id, username) for each member, oldest membership first."""
        members = await db.execute(
            select(ChannelMember.user_id, User.username)
            .join(User, User.id == ChannelMember.user_id)
            .where(ChannelMember.channel_id == channel_id)
            .order_by(ChannelMember.joined_at)
        )
        return [(str(user_id), username) for user_id, username in members.all()]

    @staticmethod
    async def mark_read(
        db: AsyncSession, user_id: str, channel_id: str, *, up_to_seq: int | None
    ) -> int | None:
        """Move the read position forward to `up_to_seq`, never back.

        Capped at the channel's counter, so a client cannot read messages that
        do not exist yet; None reads everything there is. One conditional
        UPDATE, so two tabs marking at once cannot move it backwards between a
        read and a write. Returns the position, or None when the caller is not
        a member.
        """
        counter = (
            select(Channel.last_seq).where(Channel.id == channel_id).scalar_subquery()
        )
        target = counter if up_to_seq is None else func.least(up_to_seq, counter)
        result = await db.execute(
            update(ChannelMember)
            .where(
                ChannelMember.user_id == user_id,
                ChannelMember.channel_id == channel_id,
            )
            .values(last_read_seq=func.greatest(ChannelMember.last_read_seq, target))
            .returning(ChannelMember.last_read_seq)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def count_unread(
        db: AsyncSession, user_id: str, channel_id: str, after_seq: int
    ) -> int:
        """Other people's messages in one channel numbered after `after_seq`."""
        result = await db.execute(
            select(func.count()).where(
                Message.channel_id == channel_id,
                Message.sender_id != user_id,
                Message.seq > after_seq,
                Message.deleted_at.is_(None),
            )
        )
        return result.scalar_one()
