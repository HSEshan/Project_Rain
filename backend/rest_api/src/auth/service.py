import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog
from fastapi import Depends
from fastapi.security import OAuth2PasswordRequestForm
from libs.db import RefreshToken, User, generate_id, generate_timestamp
from libs.sessions import is_revoked, mark_revoked
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.schemas import Token, UserCreate, UserResponse
from src.auth.utils import (
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
    parse_login_method,
    session_of,
)
from src.core.config import REVOCATION_SECONDS, settings
from src.database.core import get_db
from src.database.service import BaseService
from src.realtime import events
from src.realtime.publisher import realtime_publisher
from src.utils.exceptions import (
    AlreadyExistsException,
    NotFoundException,
    UnauthorizedException,
)
from src.utils.hashing import (
    DUMMY_PASSWORD_HASH,
    get_password_hash,
    verify_password,
)

logger = structlog.get_logger()

# A sign-out does not wait for Redis. The gateway rechecks its sessions against
# the list every minute, so a lost notice only delays the close.
NOTICE_TIMEOUT_SECONDS = 1


@dataclass
class IssuedSession:
    """Both halves of a session, for the route that has the `Response`.

    The refresh token is a raw string exactly once, here, on its way into a
    `Set-Cookie`. Nothing stores it and nothing logs it: the database has only
    its hash, and this object does not outlive the request.
    """

    access_token: Token
    refresh_token: str
    refresh_expires_at: datetime


class AuthService(BaseService):

    async def get_user_by_id(self, user_id: str) -> User:
        result = await self.db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise NotFoundException("User not found")
        return user

    async def get_user_by_email(self, email: str) -> User | None:
        """The account for an email address, ignoring case.

        Addresses are stored lowercase from 2026-11-29 on, but older rows keep
        the case they were registered with, and nothing has rewritten them. So
        an exact match comes first, and only without one is the address
        compared case-insensitively. If that finds more than one account (the
        same address registered twice in different case before registration
        normalised it), none is returned rather than picking one: neither of
        those could sign in by email before this, and choosing would hand one
        person's sign-in to the other's password check.
        """
        result = await self.db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()
        if user is not None:
            return user

        result = await self.db.execute(
            select(User).where(func.lower(User.email) == email.lower()).limit(2)
        )
        matches = result.scalars().all()
        if len(matches) == 1:
            return matches[0]
        if matches:
            logger.warning("Email matches several accounts by case, refusing")
        return None

    async def email_taken(self, email: str) -> bool:
        """Whether any account already has this address, in any case."""
        result = await self.db.execute(
            select(User.id).where(func.lower(User.email) == email.lower()).limit(1)
        )
        return result.first() is not None

    async def get_user_by_username(self, username: str) -> User | None:
        """Ignoring case, so nobody can pass for "Eshan" by registering "eshan".

        The exact name first: accounts from before that rule may differ only in case.
        """
        result = await self.db.execute(
            select(User)
            .where(func.lower(User.username) == username.lower())
            .order_by((User.username == username).desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def register_user(self, user: UserCreate) -> UserResponse:
        async with self.db.begin():
            if await self.email_taken(user.email):
                raise AlreadyExistsException("User with this email already exists")
            user_exists = await self.get_user_by_username(user.username)
            if user_exists:
                raise AlreadyExistsException("User with this username already exists")

            user = User(
                email=user.email,
                username=user.username,
                password_hash=await get_password_hash(user.password),
            )
            self.db.add(user)
            await self.db.flush()
            await self.db.refresh(user)
        return UserResponse(id=str(user.id), username=user.username, email=user.email)

    async def login_user(self, form_data: OAuth2PasswordRequestForm) -> IssuedSession:
        """One answer for "no such account" and "wrong password".

        It used to be two: 404 for an unknown account, 401 for a bad password.
        That turns the sign-in form into an oracle — submit an email, read the
        status code, learn whether someone has an account here — which is worth
        nothing to a person signing in and quite a lot to someone building a
        list of targets. The UI already showed one message for both; this makes
        the API agree, because the status code was the half that actually
        leaked.

        The comparison is deliberately still run against a dummy hash when the
        account does not exist. Without it, an unknown email returns in
        microseconds and a real one takes the ~60ms bcrypt costs, and the same
        question is answered by a stopwatch instead.
        """
        login_method = parse_login_method(form_data.username)
        if login_method == "email":
            user_to_login = await self.get_user_by_email(form_data.username.lower())
        else:
            user_to_login = await self.get_user_by_username(form_data.username)

        password_hash = (
            user_to_login.password_hash if user_to_login else DUMMY_PASSWORD_HASH
        )
        password_ok = await verify_password(
            plain_password=form_data.password,
            hashed_password=password_hash,
        )
        if not user_to_login or not password_ok:
            raise UnauthorizedException("Incorrect email or password")

        return await self.issue_session(user_to_login)

    async def delete_user(self, user_id: str):
        user = await self.get_user_by_id(user_id)
        await self.db.delete(user)
        await self.db.commit()
        return True

    # ------------------------------------------------------------------
    # Sessions (Phase 15)
    #
    # Three entry points, one shape: `issue_session` starts a family at
    # sign-in, `rotate_session` moves it forward, `revoke_session` ends it.
    # Everything else here is private and exists to keep those three honest.
    # ------------------------------------------------------------------

    async def issue_session(self, user: User) -> IssuedSession:
        """A fresh family. Called by sign-in, and by the demo login."""
        expires_at = generate_timestamp(timedelta(days=settings.REFRESH_TOKEN_DAYS))
        family_id = generate_id()
        raw = self._add_refresh_token(
            user_id=str(user.id), family_id=family_id, expires_at=expires_at
        )
        # An explicit commit rather than `async with self.db.begin()`. The
        # caller has already run selects on this session, so the transaction is
        # open — opening another raises "transaction already begun", which is
        # the Phase 1 bug that cost an afternoon in `create_guild_channel`.
        await self.db.commit()

        access = await self._access_token(user, family_id)
        return IssuedSession(
            access_token=access, refresh_token=raw, refresh_expires_at=expires_at
        )

    @staticmethod
    async def _access_token(user: User, family_id: str) -> Token:
        return await create_access_token(
            str(user.id),
            user.email,
            user.username,
            session_id=family_id,
        )

    async def rotate_session(self, raw_token: str | None) -> IssuedSession:
        """Spend one refresh token, issue its successor.

        Every failure here is 401 with the same sentence. The client's only
        useful response is to sign in again, and distinguishing "no cookie"
        from "expired" from "we revoked your family because someone replayed a
        token" would tell whoever is holding a stolen token exactly which of
        those happened.
        """
        if not raw_token:
            raise UnauthorizedException("Session expired")

        now = generate_timestamp()
        row = await self._locked_by_hash(hash_refresh_token(raw_token))
        if row is None:
            raise UnauthorizedException("Session expired")

        if row.revoked_at is not None:
            row = await self._resolve_replay(row, now)

        if row.expires_at <= now:
            # The absolute end of the sign-in this family came from. Nothing to
            # revoke: an expired token authenticates nothing either way.
            raise UnauthorizedException("Session expired")

        user = await self._user_for_session(row.user_id)

        row.revoked_at = now
        raw = self._add_refresh_token(
            user_id=row.user_id,
            family_id=row.family_id,
            # Inherited, not extended. This is what makes REFRESH_TOKEN_DAYS an
            # absolute session lifetime rather than an idle timeout: a session
            # in constant use still ends 30 days after the sign-in that started
            # it. Handing the successor a fresh expiry here is the one-line
            # change to sliding sessions, and it means no session ever ends on
            # its own.
            expires_at=row.expires_at,
        )
        await self._delete_expired_for(row.user_id, now)
        await self.db.commit()

        access = await self._access_token(user, str(row.family_id))
        return IssuedSession(
            access_token=access, refresh_token=raw, refresh_expires_at=row.expires_at
        )

    async def revoke_session(
        self, raw_token: str | None, access_token: str | None = None
    ) -> None:
        """Sign out. Ends the family, not just the token presented.

        The family *is* the session, so leaving its live token valid would mean
        "sign out" logged you out of the tab you clicked it in and nothing
        else. Silent when the token is unknown or already dead: a sign-out that
        can fail is a sign-out people learn to distrust, and there is nothing
        the client could do about the error anyway.
        """
        row = None
        # Locked, so a renewal in progress finishes first. Otherwise the family
        # would be revoked without the successor that renewal was about to add.
        if raw_token:
            row = await self._locked_by_hash(hash_refresh_token(raw_token))
        if row is None:
            # After its 30 days a session has no refresh token left, but its last
            # access token can work for up to an hour more.
            session = session_of(access_token)
            if session and not await is_revoked(realtime_publisher.redis, session[1]):
                await self._end_family(*session, generate_timestamp(), was_live=True)
            return
        # The token presented may already be spent, so the live one is locked too
        await self._family_head(row.family_id)
        await self._end_family(row.user_id, row.family_id, generate_timestamp())

    def _add_refresh_token(
        self, user_id: str, family_id: str, expires_at: datetime
    ) -> str:
        """Stage one token and return the raw value. The caller commits."""
        raw = generate_refresh_token()
        self.db.add(
            RefreshToken(
                user_id=user_id,
                family_id=family_id,
                token_hash=hash_refresh_token(raw),
                expires_at=expires_at,
            )
        )
        return raw

    async def _locked_by_hash(self, token_hash: str) -> RefreshToken | None:
        """`FOR UPDATE`, so two rotations of the same token are serialised.

        Without the lock, two requests carrying one token both read
        `revoked_at IS NULL`, both rotate, and the family ends up with two live
        tokens — which is precisely the state reuse detection exists to treat
        as theft. With it, the second waits, re-reads a row that is now
        revoked, and takes the replay path below.
        """
        result = await self.db.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def _resolve_replay(self, row: RefreshToken, now: datetime) -> RefreshToken:
        """A token that has already been spent. Duplicate request, or theft?

        There is no way to tell them apart from the token alone, so the timing
        decides. Inside the grace window the ordinary explanation is two of the
        user's own tabs waking up together, or a retried request: the family's
        live token is still there and untouched, so the request is served from
        it and nobody is signed out. Outside the window the ordinary
        explanation is that someone kept a copy — the legitimate browser has
        long since moved on — and the whole family goes, because there is no
        way to know which of the two holders is the real one.

        The trade is deliberate and narrow: an attacker who replays a stolen
        token within `REFRESH_REUSE_GRACE_SECONDS` of its legitimate use gets a
        session. They would also win that race by being fractionally faster, so
        the grace window buys them very little, and the alternative costs real
        users their session every time two tabs refresh at once.
        """
        grace = timedelta(seconds=settings.REFRESH_REUSE_GRACE_SECONDS)
        # Twice, because the first may have waited for the live token while another
        # request renewed it. Postgres then answers with neither that token, now
        # spent, nor its successor, which is newer than the query.
        head = await self._family_head(row.family_id) or await self._family_head(
            row.family_id
        )
        if head is not None and row.revoked_at is not None:
            if now - row.revoked_at <= grace:
                logger.info(
                    "Refresh token replayed inside the grace window",
                    user_id=str(row.user_id),
                    family_id=str(row.family_id),
                )
                return head

        logger.warning(
            "Refresh token reuse detected, revoking family",
            user_id=str(row.user_id),
            family_id=str(row.family_id),
            # Whether a live token existed says which case this is: with one,
            # someone replayed an old token against a working session; without,
            # the family was already dead and this is a stale browser.
            had_live_token=head is not None,
        )
        await self._end_family(row.user_id, row.family_id, now)
        raise UnauthorizedException("Session expired")

    async def _family_head(self, family_id: str) -> RefreshToken | None:
        """The one token of a family that has not been rotated away yet."""
        result = await self.db.execute(
            select(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .order_by(RefreshToken.issued_at.desc())
            .with_for_update()
        )
        return result.scalars().first()

    async def _end_family(
        self, user_id: str, family_id: str, now: datetime, was_live: bool = False
    ) -> None:
        """End the session everywhere: no more renewals, no more use of the
        access tokens already out, and its sockets closed. Commits.

        `was_live` says so when there may be no refresh token left to show it."""
        user_id, family_id = str(user_id), str(family_id)
        ended = await self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self.db.commit()
        # The list before the event: a socket connecting right now is either
        # registered in time for the event, or checks the list after it.
        await mark_revoked(
            realtime_publisher.redis,
            family_id,
            ttl_seconds=REVOCATION_SECONDS,
        )
        if not ended.rowcount and not was_live:
            # Over already, and the gateways were told then. Without this, one dead
            # token could be sent again and again to make work for them.
            return
        try:
            async with asyncio.timeout(NOTICE_TIMEOUT_SECONDS):
                await realtime_publisher.publish(
                    events.session_revoked(user_id=user_id, session_id=family_id)
                )
        except TimeoutError:
            logger.warning("Gateways not told a session ended", session=family_id)

    async def _delete_expired_for(self, user_id: str, now: datetime) -> None:
        """The only cleanup there is, and it is enough.

        Revoked rows have to survive their own revocation — they are what reuse
        detection reads — so the table only ever shrinks here. Bounded by one
        user's rows and run on the path that creates them, which means it keeps
        pace without a cron job that nobody would notice had stopped.
        """
        await self.db.execute(
            delete(RefreshToken).where(
                RefreshToken.user_id == user_id,
                RefreshToken.expires_at < now,
            )
        )

    async def _user_for_session(self, user_id: str) -> User:
        """Like `get_user_by_id`, but 401 rather than 404.

        A deleted account takes its tokens with it (`ondelete="CASCADE"`), so
        this should be unreachable; if it ever is reached, the answer a refresh
        owes the client is "sign in again", not "no such user".
        """
        result = await self.db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise UnauthorizedException("Session expired")
        return user


def get_auth_service(db: AsyncSession = Depends(get_db)):
    return AuthService(db)
