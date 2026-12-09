from collections import defaultdict

from datetime import datetime

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from libs.db import Channel, ChannelMember, ChannelType, Message, User
from src.channel.schemas import DMChannelCreate
from src.utils.exceptions import NotFoundException


class ChannelRepository:

    @staticmethod
    async def delete_channels(db: AsyncSession, channel_ids: list[str]) -> None:
        """Drop channels and everything that points at them.

        Order matters: `messages` and `channel_members` both have a foreign key
        to `channels` with no cascade, so they go first. Attachments need
        nothing here: their foreign key sets null, and the media sweep collects
        them like any other unclaimed upload.
        """
        if not channel_ids:
            return
        await db.execute(delete(Message).where(Message.channel_id.in_(channel_ids)))
        await db.execute(
            delete(ChannelMember).where(ChannelMember.channel_id.in_(channel_ids))
        )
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
    async def get_channels_by_guild_ids(
        db: AsyncSession, guild_ids: list[str]
    ) -> list[Channel]:
        channel = await db.execute(
            select(Channel).where(Channel.guild_id.in_(guild_ids))
        )
        result = channel.scalars().all()
        if not result:
            raise NotFoundException("No channels found for these guilds")
        return result

    @staticmethod
    async def get_user_channels(db: AsyncSession, user_id: str) -> list[Channel]:
        channel_members = await db.execute(
            select(ChannelMember.channel_id).where(ChannelMember.user_id == user_id)
        )
        channel_ids = channel_members.scalars().all()
        channels = await db.execute(select(Channel).where(Channel.id.in_(channel_ids)))
        return channels.scalars().all()

    @staticmethod
    async def get_read_states(db: AsyncSession, user_id: str) -> list[dict]:
        """Read position, newest message and unread count for each of the
        user's channels. Grouped queries over `messages.channel_id`, which is
        indexed, rather than one per channel.
        """
        members = (
            await db.execute(
                select(
                    ChannelMember.channel_id,
                    ChannelMember.last_read_seq,
                    func.coalesce(ChannelMember.last_read_at, ChannelMember.joined_at),
                ).where(ChannelMember.user_id == user_id)
            )
        ).all()
        if not members:
            return []
        channel_ids = [row[0] for row in members]

        newest_seq = (
            select(Message.channel_id, func.max(Message.seq).label("seq"))
            .where(Message.channel_id.in_(channel_ids), Message.deleted_at.is_(None))
            .group_by(Message.channel_id)
            .subquery()
        )
        newest = {
            channel_id: (seq, created_at)
            for channel_id, seq, created_at in (
                await db.execute(
                    select(newest_seq.c.channel_id, newest_seq.c.seq, Message.created_at)
                    .join(
                        Message,
                        and_(
                            Message.channel_id == newest_seq.c.channel_id,
                            Message.seq == newest_seq.c.seq,
                        ),
                    )
                )
            ).all()
        }
        unread = dict(
            (
                await db.execute(
                    select(Message.channel_id, func.count())
                    .join(
                        ChannelMember,
                        and_(
                            ChannelMember.channel_id == Message.channel_id,
                            ChannelMember.user_id == user_id,
                        ),
                    )
                    .where(
                        Message.sender_id != user_id,
                        Message.seq > ChannelMember.last_read_seq,
                        Message.deleted_at.is_(None),
                    )
                    .group_by(Message.channel_id)
                )
            ).all()
        )
        return [
            {
                "channel_id": str(channel_id),
                "last_read_seq": read_seq,
                "last_read_at": read_at,
                "last_message_seq": newest.get(channel_id, (0, None))[0],
                "last_message_at": newest.get(channel_id, (0, None))[1],
                "unread_count": unread.get(channel_id, 0),
            }
            for channel_id, read_seq, read_at in members
        ]

    @staticmethod
    async def mark_read(
        db: AsyncSession,
        user_id: str,
        channel_id: str,
        *,
        up_to_seq: int | None,
        at: datetime,
    ) -> tuple[int, datetime] | None:
        """Move the read position forward to `up_to_seq`, never back.

        Capped at the channel's counter, so a client cannot read messages that
        do not exist yet; None reads everything there is. One conditional
        UPDATE, so two tabs marking at once cannot move it backwards between a
        read and a write. `at` keeps the deprecated `last_read_at` moving for
        the old client. None when the caller is not a member.
        """
        counter = (
            select(Channel.last_seq).where(Channel.id == channel_id).scalar_subquery()
        )
        target = counter if up_to_seq is None else func.least(up_to_seq, counter)
        read_at = func.coalesce(ChannelMember.last_read_at, ChannelMember.joined_at)
        result = await db.execute(
            update(ChannelMember)
            .where(
                ChannelMember.user_id == user_id,
                ChannelMember.channel_id == channel_id,
            )
            .values(
                last_read_seq=func.greatest(ChannelMember.last_read_seq, target),
                last_read_at=func.greatest(read_at, at),
            )
            .returning(ChannelMember.last_read_seq, ChannelMember.last_read_at)
        )
        row = result.one_or_none()
        return (row[0], row[1]) if row else None

    @staticmethod
    async def seq_at(db: AsyncSession, channel_id: str, at: datetime) -> int:
        """The newest message number created by `at`: what a time meant as a
        read position. Only for the deprecated `up_to`."""
        result = await db.execute(
            select(func.coalesce(func.max(Message.seq), 0)).where(
                Message.channel_id == channel_id, Message.created_at <= at
            )
        )
        return result.scalar_one()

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

    @staticmethod
    async def get_channel_participants(
        db: AsyncSession, current_user_id: str, channel_ids: list[str]
    ) -> dict[str, list[str]]:
        """Who else is in these channels, for the ones the caller is in.

        A channel the caller is not in is left out rather than refused: this is a
        bulk read, and "who is in that DM" is not theirs to learn. It used to
        answer for any channel id at all.
        """
        own_channels = select(ChannelMember.channel_id).where(
            ChannelMember.user_id == current_user_id
        )
        channel_members = await db.execute(
            select(ChannelMember).where(
                ChannelMember.channel_id.in_(channel_ids),
                ChannelMember.channel_id.in_(own_channels),
                ChannelMember.user_id != current_user_id,
            )
        )
        channel_members = channel_members.scalars().all()
        participants = defaultdict(list)
        for channel_member in channel_members:
            participants[channel_member.channel_id].append(channel_member.user_id)
        return participants
