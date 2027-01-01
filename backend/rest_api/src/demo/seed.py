"""Create the demo account, and put it back the way it started.

Two entry points, both idempotent:

- `ensure_demo_data` creates anything in `data.DEMO` that is missing. It runs
  from the rest_api startup event so a deploy never needs a manual step.
- `reset_demo_state` deletes everything a visitor added and re-seeds the chat
  history. It runs on every demo login, which is what keeps one visitor's
  messages from greeting the next one.

Run it by hand against a live stack with:

    docker compose exec rest_api python -m src.demo.seed

The demo accounts are given a random password that is thrown away, so the only
way into the account is `POST /api/demo/login`. Nobody can sign in as `demo`
through the ordinary login form.
"""

import asyncio
import secrets
from datetime import timedelta

import structlog
from libs.db import (
    DIRECT_CHANNEL_TYPES,
    Channel,
    ChannelMember,
    ChannelType,
    FriendRequest,
    Friendship,
    Guild,
    GuildAuditEntry,
    GuildBan,
    GuildInvite,
    GuildInviteLink,
    GuildMember,
    GuildMemberRole,
    GuildMemberStatus,
    Message,
    User,
    allocate_seqs,
    generate_id,
    generate_timestamp,
)
from libs.demo import DEMO_EMAIL
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from src.channel.repository import ChannelRepository
from src.demo.data import (
    DEMO,
    DEMO_BIO,
    DEMO_GUILD_DESCRIPTION,
    DEMO_GUILD_NAME,
    DEMO_USERNAME,
)
from src.media.storage import delete_quietly
from src.utils.hashing import get_password_hash

logger = structlog.get_logger()


async def _ensure_user(db: AsyncSession, username: str, email: str, bio: str | None = None) -> User:
    """Get the seeded account for this email, creating it if it is missing.

    Email is the lookup key, not username: the address is on a domain nobody
    can register, whereas a username is only a display choice. If the preferred
    username is already taken by a real account, a suffix is added rather than
    failing the whole seed.
    """
    existing = await db.execute(select(User).where(User.email == email))
    user = existing.scalar_one_or_none()
    if user:
        # Canonical data, so it is re-applied rather than left at whatever a
        # previous visitor typed. The demo account's own bio is editable by
        # whoever is signed in to it, and this is what puts it back.
        if user.bio != bio:
            user.bio = bio
        return user

    taken = await db.execute(select(User.id).where(func.lower(User.username) == username.lower()))
    if taken.scalar_one_or_none():
        username = f"{username}_{secrets.token_hex(2)}"
        logger.warning("Demo username was taken, using a suffix", username=username)

    user = User(
        id=generate_id(),
        username=username,
        email=email,
        bio=bio,
        # Deliberately unusable. Nothing stores or transmits this value, so the
        # account cannot be reached through /auth/login.
        password_hash=await get_password_hash(secrets.token_urlsafe(32)),
    )
    db.add(user)
    await db.flush()
    logger.info("Created demo account", username=username)
    return user


async def _ensure_membership(db: AsyncSession, channel_id: str, user_id: str) -> None:
    existing = await db.execute(
        select(ChannelMember.id).where(
            ChannelMember.channel_id == channel_id,
            ChannelMember.user_id == user_id,
        )
    )
    if existing.scalar_one_or_none():
        return
    db.add(ChannelMember.joining(channel_id, user_id))


async def _ensure_friendship(db: AsyncSession, user_a: str, user_b: str) -> None:
    # `friendships` has a composite primary key, and the pair is stored in a
    # fixed order so one relationship cannot be inserted twice
    first, second = sorted([str(user_a), str(user_b)])
    existing = await db.execute(
        select(Friendship).where(Friendship.user_1_id == first, Friendship.user_2_id == second)
    )
    if existing.scalar_one_or_none():
        return
    db.add(Friendship(user_1_id=first, user_2_id=second))


async def _ensure_dm_channel(db: AsyncSession, user_a: str, user_b: str) -> Channel:
    """The DM shared by two users, created if they do not have one yet."""
    a_channels = select(ChannelMember.channel_id).where(ChannelMember.user_id == user_a)
    existing = await db.execute(
        select(Channel)
        .join(ChannelMember, ChannelMember.channel_id == Channel.id)
        .where(
            Channel.type == ChannelType.DM,
            ChannelMember.user_id == user_b,
            Channel.id.in_(a_channels),
        )
        .order_by(Channel.created_at, Channel.id)
        .limit(1)
    )
    channel = existing.scalars().first()
    if channel:
        await _ensure_membership(db, channel.id, user_a)
        await _ensure_membership(db, channel.id, user_b)
        return channel

    channel = Channel(id=generate_id(), type=ChannelType.DM)
    db.add(channel)
    await db.flush()
    db.add(ChannelMember.joining(channel.id, user_a))
    db.add(ChannelMember.joining(channel.id, user_b))
    await db.flush()
    return channel


async def ensure_demo_data(db: AsyncSession) -> User:
    user, _, _ = await _ensure_demo_data(db)
    return user


def _reset_channels(demo_id: str, cast: list[str], guild_ids: list[str]):
    joined = select(ChannelMember.channel_id).where(ChannelMember.user_id == demo_id)
    # Leaving a group transfers ownership. Include cast-only groups even
    # after the visitor leaves, without touching other people's groups.
    outsiders = select(ChannelMember.channel_id).where(ChannelMember.user_id.notin_(cast))
    return or_(
        Channel.guild_id.in_(guild_ids),
        Channel.type.in_(DIRECT_CHANNEL_TYPES) & Channel.id.in_(joined),
        (Channel.type == ChannelType.GROUP_DM)
        & Channel.owner_id.in_(cast)
        & Channel.id.notin_(outsiders),
    )


async def _lock_reset_rows(db: AsyncSession, demo_id: str) -> None:
    # Repair can already write members and channels. Lock every owned guild
    # first, then both retained and discarded channels in one ordered scan.
    cast = [user.id for user in (await _seed_users(db)).values()]
    guilds = await db.scalars(
        select(Guild.id).where(Guild.owner_id.in_(cast)).order_by(Guild.id).with_for_update()
    )
    await db.execute(
        select(Channel.id)
        .where(_reset_channels(demo_id, cast, list(guilds)))
        .order_by(Channel.id)
        .with_for_update()
    )


async def _ensure_demo_data(
    db: AsyncSession, *, resetting: bool = False
) -> tuple[User, Guild, set[str]]:
    """Create every account, the guild, its channels and the friendships.

    Safe to call on a database that already has all of it; each piece is looked
    up before it is created. Does not touch messages, `reset_demo_state` owns
    those.
    """
    # Two sign-ins at once take turns here, or both would find the same thing
    # missing and both add it. `key_share` leaves the account's messages alone.
    await db.execute(
        select(User.id).where(User.email == DEMO_EMAIL).with_for_update(key_share=True)
    )
    demo_user = await _ensure_user(db, DEMO_USERNAME, DEMO_EMAIL, DEMO_BIO)
    if resetting:
        await _lock_reset_rows(db, demo_user.id)

    companions: dict[str, User] = {}
    for definition in DEMO.companions:
        companions[definition.username] = await _ensure_user(
            db, definition.username, definition.email, definition.bio
        )

    # --- the guild -------------------------------------------------------
    guild_result = await db.execute(
        # IDs are random UUIDs. Only use them to break timestamp ties.
        select(Guild)
        .where(
            Guild.name == DEMO_GUILD_NAME,
            Guild.owner_id == demo_user.id,
            Guild.deleted_at.is_(None),
        )
        .order_by(Guild.created_at, Guild.id)
        .limit(1)
    )
    guild = guild_result.scalar_one_or_none()
    if not guild:
        guild = Guild(
            id=generate_id(),
            name=DEMO_GUILD_NAME,
            description=DEMO_GUILD_DESCRIPTION,
            owner_id=demo_user.id,
        )
        db.add(guild)
        await db.flush()
        logger.info("Created demo guild", guild_id=str(guild.id))
    # Canonical, like a seeded bio. The visitor owns this guild, so they can
    # rewrite it. A rename needs nothing here: the lookup above then misses, a
    # fresh guild is built, and the renamed one is deleted as a stray.
    elif guild.description != DEMO_GUILD_DESCRIPTION:
        guild.description = DEMO_GUILD_DESCRIPTION

    # The visitor is an admin so they can try creating a channel and inviting
    members = {demo_user.id: GuildMemberRole.ADMIN} | {
        user.id: GuildMemberRole.MEMBER for user in companions.values()
    }
    for user_id, role in members.items():
        existing = await db.execute(
            select(GuildMember).where(
                GuildMember.guild_id == guild.id, GuildMember.user_id == user_id
            )
        )
        member = existing.scalar_one_or_none()
        if not member:
            db.add(
                GuildMember(
                    guild_id=guild.id,
                    user_id=user_id,
                    role=role,
                    status=GuildMemberStatus.ACTIVE,
                )
            )
        # A visitor can promote the cast, and the next one should not find them
        # already promoted.
        elif member.role != role:
            member.role = role
    await db.flush()

    # --- its channels ----------------------------------------------------
    keep_ids: set[str] = set()
    for definition in DEMO.channels:
        existing = await db.execute(
            select(Channel)
            .where(
                Channel.guild_id == guild.id,
                Channel.name == definition.name,
                Channel.type == definition.type,
                Channel.deleted_at.is_(None),
            )
            .order_by(Channel.created_at, Channel.id)
            .limit(1)
        )
        channel = existing.scalar_one_or_none()
        if not channel:
            channel = Channel(
                id=generate_id(),
                name=definition.name,
                type=definition.type,
                guild_id=guild.id,
                description=definition.description,
            )
            db.add(channel)
            await db.flush()
        else:
            channel.description = definition.description
        keep_ids.add(channel.id)

        # Membership of the channel, not of the guild, is what routes events
        for user_id in members:
            await _ensure_membership(db, channel.id, user_id)
    await db.flush()

    # --- friends and their DMs -------------------------------------------
    for definition in DEMO.companions:
        if not definition.friend:
            continue
        companion = companions[definition.username]
        await _ensure_friendship(db, demo_user.id, companion.id)
        dm = await _ensure_dm_channel(db, demo_user.id, companion.id)
        keep_ids.add(dm.id)
    await db.flush()

    # --- one unanswered friend request -----------------------------------
    if DEMO.pending_requester:
        requester = await _ensure_user(
            db,
            DEMO.pending_requester.username,
            DEMO.pending_requester.email,
            DEMO.pending_requester.bio,
        )
        # A visitor may have declined and then asked back. Only one request fits
        # between two people, so theirs makes way for the seeded one.
        await db.execute(
            delete(FriendRequest).where(
                FriendRequest.from_user_id == demo_user.id,
                FriendRequest.to_user_id == requester.id,
            )
        )
        existing = await db.execute(
            select(FriendRequest)
            .where(
                FriendRequest.from_user_id == requester.id,
                FriendRequest.to_user_id == demo_user.id,
            )
            .limit(1)
        )
        if not existing.scalar_one_or_none():
            db.add(
                FriendRequest(
                    id=generate_id(),
                    from_user_id=requester.id,
                    to_user_id=demo_user.id,
                )
            )
    await db.flush()

    return demo_user, guild, keep_ids


async def _seed_users(db: AsyncSession) -> dict[str, User]:
    """Every seeded account, keyed by username, for message authorship."""
    emails = [DEMO_EMAIL, *(c.email for c in DEMO.companions)]
    if DEMO.pending_requester:
        emails.append(DEMO.pending_requester.email)
    result = await db.execute(select(User).where(User.email.in_(emails)))
    return {user.email.split("@")[0]: user for user in result.scalars().all()}


async def reset_demo_state(db: AsyncSession, stale_media: list[str] | None = None) -> User:
    """Return the demo account to exactly what `data.DEMO` describes.

    A visitor can do anything a real user can: send messages, create a guild,
    add a channel, send a friend request. Without this the account would
    accumulate every visitor's leftovers, and the next person would be reading
    a stranger's chat. Called on every demo login.

    Images a visitor uploaded are undone too. Avatars on the seeded accounts
    and the demo guild's icon are cleared here, and their storage keys are
    appended to `stale_media` for the caller to delete *after* its commit (same
    rule as publishing). Message attachments need nothing: deleting a message
    sets its attachments' `message_id` to null, and the media sweep collects
    them like any other unsent upload.

    Deliberately not published as realtime events. A second visitor who is
    signed in at the same moment will see a stale view until their next fetch,
    which is inherent to sharing one account and is the tradeoff taken here.
    """
    demo_user, demo_guild, keep_ids = await _ensure_demo_data(db, resetting=True)
    users = await _seed_users(db)
    seed_user_ids = [user.id for user in users.values()]
    # The cast the seed makes friends with the demo account. Narrower than
    # `seed_user_ids`: the pending requester is in the cast but is not a
    # friend, and a visitor who accepts their request must not leave that
    # friendship (and its DM) behind for the request to be re-seeded on top of.
    friend_ids = [
        users[companion.username].id
        for companion in DEMO.companions
        if companion.friend and companion.username in users
    ]

    # --- images a visitor uploaded ---------------------------------------
    # The seed defines no avatars and no icon, so anything set is a visitor's.
    for user in users.values():
        if user.avatar_key:
            if stale_media is not None:
                stale_media.append(user.avatar_key)
            user.avatar_key = None
    if demo_guild.icon_key:
        if stale_media is not None:
            stale_media.append(demo_guild.icon_key)
        demo_guild.icon_key = None

    # --- guilds the visitor created --------------------------------------
    # Owned by anyone in the cast rather than by the visitor, because the visitor
    # can transfer a guild to one of them, the demo guild included. The lookup
    # above then builds a fresh one, and the old one is caught here. So is one the
    # visitor deleted: the demo does not wait for the purge.
    stray_guilds = await db.execute(
        select(Guild.id, Guild.icon_key).where(
            Guild.owner_id.in_(seed_user_ids), Guild.id != demo_guild.id
        )
    )
    for guild_id, icon_key in stray_guilds.all():
        if icon_key and stale_media is not None:
            stale_media.append(icon_key)
        channel_ids = (
            (await db.execute(select(Channel.id).where(Channel.guild_id == guild_id)))
            .scalars()
            .all()
        )
        await ChannelRepository.erase_channels(db, list(channel_ids))
        await db.execute(delete(GuildInvite).where(GuildInvite.guild_id == guild_id))
        await db.execute(delete(GuildMember).where(GuildMember.guild_id == guild_id))
        await db.execute(delete(Guild).where(Guild.id == guild_id))

    # --- guilds the visitor joined, and invites they were sent ------------
    await db.execute(
        delete(ChannelMember).where(
            ChannelMember.user_id == demo_user.id,
            ChannelMember.channel_id.in_(
                select(Channel.id).where(
                    Channel.guild_id.is_not(None), Channel.guild_id != demo_guild.id
                )
            ),
        )
    )
    await db.execute(
        delete(GuildMember).where(
            GuildMember.user_id == demo_user.id,
            GuildMember.guild_id != demo_guild.id,
        )
    )
    await db.execute(delete(GuildInvite).where(GuildInvite.user_id == demo_user.id))
    await db.execute(delete(GuildInvite).where(GuildInvite.inviter_id == demo_user.id))

    await db.execute(delete(GuildBan).where(GuildBan.guild_id == demo_guild.id))
    await db.execute(delete(GuildAuditEntry).where(GuildAuditEntry.guild_id == demo_guild.id))

    # --- invite links, and anyone who came in through one -----------------
    # A link is the one way a visitor can pull strangers into the demo guild, and
    # the next visitor should not find them there.
    await db.execute(
        delete(GuildInviteLink).where(
            or_(
                GuildInviteLink.guild_id == demo_guild.id,
                GuildInviteLink.creator_id == demo_user.id,
            )
        )
    )
    await db.execute(
        delete(ChannelMember).where(
            ChannelMember.user_id.notin_(seed_user_ids),
            ChannelMember.channel_id.in_(
                select(Channel.id).where(Channel.guild_id == demo_guild.id)
            ),
        )
    )
    await db.execute(
        delete(GuildMember).where(
            GuildMember.guild_id == demo_guild.id,
            GuildMember.user_id.notin_(seed_user_ids),
        )
    )

    # --- channels the visitor added to the demo guild ---------------------
    # Keep the exact channels selected above, including just one DM per friend.
    stray_channels = await db.scalars(
        select(Channel.id).where(
            Channel.id.notin_(keep_ids),
            _reset_channels(demo_user.id, seed_user_ids, [demo_guild.id]),
        )
    )
    await ChannelRepository.erase_channels(db, list(stray_channels))

    # --- friendships but the seeded ones, and every request ---------------
    await db.execute(
        delete(Friendship).where(
            or_(
                (Friendship.user_1_id == demo_user.id) & Friendship.user_2_id.notin_(friend_ids),
                (Friendship.user_2_id == demo_user.id) & Friendship.user_1_id.notin_(friend_ids),
            )
        )
    )
    await db.execute(
        delete(FriendRequest).where(
            or_(
                FriendRequest.from_user_id == demo_user.id,
                FriendRequest.to_user_id == demo_user.id,
            )
        )
    )
    await db.flush()

    # The seeded data may have just been partially removed above (a visitor who
    # left the guild, or deleted a DM), so rebuild before re-seeding messages.
    demo_user = await ensure_demo_data(db)
    await _seed_messages(db, demo_user, demo_guild, users, keep_ids)
    return demo_user


async def _seed_messages(
    db: AsyncSession,
    demo_user: User,
    demo_guild: Guild,
    users: dict[str, User],
    keep_ids: set[str],
) -> None:
    """Replace history only in the channels retained by this reset."""
    await db.execute(delete(Message).where(Message.channel_id.in_(keep_ids)))

    def build(channel_id: str, scripted) -> list[Message]:
        rows = []
        for line in scripted:
            author = users.get(line.author)
            if not author:
                continue
            rows.append(
                Message(
                    id=generate_id(),
                    content=line.text,
                    sender_id=author.id,
                    channel_id=channel_id,
                    # Relative, so the history reads as recent however long ago
                    # this was deployed
                    created_at=generate_timestamp(timedelta(minutes=-line.minutes_ago)),
                )
            )
        return rows

    messages: list[Message] = []

    for name, scripted in DEMO.guild_messages.items():
        channel = await db.execute(
            select(Channel).where(
                Channel.guild_id == demo_guild.id,
                Channel.name == name,
                Channel.id.in_(keep_ids),
            )
        )
        channel = channel.scalar_one_or_none()
        if channel:
            messages.extend(build(channel.id, scripted))

    dm_channel_ids: list[str] = []
    for username, scripted in DEMO.dm_messages.items():
        companion = users.get(username)
        if not companion:
            continue
        channel = await _ensure_dm_channel(db, demo_user.id, companion.id)
        dm_channel_ids.append(channel.id)
        messages.extend(build(channel.id, scripted))

    # Numbered in time order, which is the order the script reads in. The
    # counters carry on from before the wipe rather than restarting at 1: a
    # number once handed out is never reused.
    messages.sort(key=lambda m: (str(m.channel_id), m.created_at))
    # A DM channel created above may only be pending; the counter it holds
    # has to exist in the database before it can be moved
    await db.flush()
    seqs = await allocate_seqs(db, [m.channel_id for m in messages])
    for message in messages:
        message.seq = message.change_seq = seqs[str(message.channel_id)].pop(0)

    db.add_all(messages)
    await db.flush()
    logger.info("Reseeded demo messages", count=len(messages))
    await _seed_read_state(db, demo_user, dm_channel_ids, messages)


async def _seed_read_state(
    db: AsyncSession,
    demo_user: User,
    dm_channel_ids: list[str],
    messages: list[Message],
) -> None:
    """Everything read, except the newest message in the most recent DM.

    A visitor should arrive to one unread conversation, so the unread mark is
    something they see rather than read about, and not to a sidebar where
    every row is shouting. Without this the read position is whatever the last
    visitor left, which is arbitrary.
    """
    await db.execute(
        update(ChannelMember)
        .where(ChannelMember.user_id == demo_user.id)
        .values(
            last_read_seq=select(Channel.last_seq)
            .where(Channel.id == ChannelMember.channel_id)
            .scalar_subquery(),
        )
    )
    from_others = [
        m for m in messages if m.channel_id in dm_channel_ids and m.sender_id != demo_user.id
    ]
    if not from_others:
        return
    newest = max(from_others, key=lambda m: m.created_at)
    await db.execute(
        update(ChannelMember)
        .where(
            ChannelMember.user_id == demo_user.id,
            ChannelMember.channel_id == newest.channel_id,
        )
        .values(last_read_seq=newest.seq - 1)
    )


async def seed_demo(session_factory) -> None:
    """Create the demo account if missing and reset it. One transaction."""
    stale_media: list[str] = []
    async with session_factory() as session, session.begin():
        await reset_demo_state(session, stale_media)
    await delete_quietly(stale_media)
    logger.info("Demo data is seeded")


if __name__ == "__main__":
    from src.database.core import AsyncSessionLocal

    asyncio.run(seed_demo(AsyncSessionLocal))
