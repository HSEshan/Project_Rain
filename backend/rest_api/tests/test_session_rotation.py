"""Refresh rotation against a real table, and what an access token must be.

`test_sessions.py` covers the cookie with a stubbed service. This covers the
service: a token is spent once, its successor inherits the family's expiry, a
replay inside the grace window is served, a replay outside it revokes the whole
family, and logout ends the family rather than one token.

Concurrency (`FOR UPDATE`) is not reproducible on SQLite; the e2e suite has it.
"""

import asyncio
import base64
import json
from datetime import timedelta
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi import status
from libs.db import RefreshToken, User, generate_timestamp
from libs.event.schema import EventAction
from sqlalchemy import select, update
from src.auth import service as auth_service
from src.auth.revocations import relist_ended_sessions
from src.auth.service import AuthService
from src.auth.utils import ALGORITHM, SECRET_KEY, create_access_token, hash_refresh_token
from src.channel.service import get_channel_service
from src.core.config import settings
from src.realtime.publisher import realtime_publisher
from src.utils.exceptions import UnauthorizedException
from tests.service_db import run, side_effects, world


async def signed_in(w, name="alice"):
    person = await w.user(name)
    async with w.session() as db:
        row = await db.get(User, person.id)
        session = await AuthService(db).issue_session(row)
    return person, session


async def row_for(w, raw) -> RefreshToken | None:
    return await w.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )


async def rotate(w, raw):
    return await w.call(AuthService, "rotate_session", raw)


async def age_revocation(w, raw, seconds):
    async with w.session() as db:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw))
            .values(revoked_at=generate_timestamp(-timedelta(seconds=seconds)))
        )
        await db.commit()


def test_rotation_spends_the_token_and_the_successor_inherits_the_expiry():
    async def scenario():
        async with world() as w:
            person, first = await signed_in(w)
            second = await rotate(w, first.refresh_token)

            assert second.refresh_token != first.refresh_token
            old, new = await row_for(w, first.refresh_token), await row_for(w, second.refresh_token)
            assert old.revoked_at is not None
            assert new.revoked_at is None
            assert new.family_id == old.family_id
            # Absolute session lifetime, not sliding
            assert new.expires_at == old.expires_at
            assert second.refresh_expires_at == first.refresh_expires_at

            claims = jwt.decode(
                second.access_token.access_token, SECRET_KEY, algorithms=[ALGORITHM]
            )
            assert claims["id"] == person.id

    run(scenario())


def test_the_database_never_holds_the_raw_token():
    async def scenario():
        async with world() as w:
            _, session = await signed_in(w)
            hashes = await w.scalars(select(RefreshToken.token_hash))
            assert session.refresh_token not in hashes
            assert hash_refresh_token(session.refresh_token) in hashes

    run(scenario())


@pytest.mark.parametrize("raw", [None, "", "never-issued"])
def test_missing_or_unknown_tokens_are_401(raw):
    async def scenario():
        async with world() as w:
            await signed_in(w)
            with pytest.raises(UnauthorizedException):
                await rotate(w, raw)

    run(scenario())


def test_an_expired_family_cannot_be_renewed():
    async def scenario():
        async with world() as w:
            _, session = await signed_in(w)
            async with w.session() as db:
                await db.execute(
                    update(RefreshToken).values(
                        expires_at=generate_timestamp(-timedelta(seconds=1))
                    )
                )
                await db.commit()
            with pytest.raises(UnauthorizedException):
                await rotate(w, session.refresh_token)

    run(scenario())


def test_a_replay_inside_the_grace_window_is_served_not_punished():
    async def scenario():
        async with world() as w:
            _, first = await signed_in(w)
            second = await rotate(w, first.refresh_token)
            # Another tab, same old cookie, a moment later
            third = await rotate(w, first.refresh_token)
            assert third.refresh_token not in (first.refresh_token, second.refresh_token)
            assert (await row_for(w, third.refresh_token)).revoked_at is None

    run(scenario())


def test_a_replay_after_the_grace_window_revokes_the_whole_family():
    async def scenario():
        async with world() as w:
            person, first = await signed_in(w)
            second = await rotate(w, first.refresh_token)
            await age_revocation(w, first.refresh_token, settings.REFRESH_REUSE_GRACE_SECONDS + 5)

            with pytest.raises(UnauthorizedException):
                await rotate(w, first.refresh_token)
            # The legitimate holder is signed out too: there is no telling who is who
            assert (await row_for(w, second.refresh_token)).revoked_at is not None
            with pytest.raises(UnauthorizedException):
                await rotate(w, second.refresh_token)

    run(scenario())


def test_reuse_in_one_family_does_not_touch_another_sign_in():
    async def scenario():
        async with world() as w:
            person, laptop = await signed_in(w)
            async with w.session() as db:
                phone = await AuthService(db).issue_session(await db.get(User, person.id))
            await rotate(w, laptop.refresh_token)
            await age_revocation(w, laptop.refresh_token, settings.REFRESH_REUSE_GRACE_SECONDS + 5)
            with pytest.raises(UnauthorizedException):
                await rotate(w, laptop.refresh_token)
            assert await rotate(w, phone.refresh_token)

    run(scenario())


def test_logout_ends_the_family_not_just_the_token():
    async def scenario():
        async with world() as w:
            _, first = await signed_in(w)
            second = await rotate(w, first.refresh_token)
            # Signing out with a stale token from the same family still ends it
            await w.call(AuthService, "revoke_session", first.refresh_token)
            with pytest.raises(UnauthorizedException):
                await rotate(w, second.refresh_token)
            # And is silent for nothing at all
            await w.call(AuthService, "revoke_session", None)
            await w.call(AuthService, "revoke_session", "never-issued")

    run(scenario())


class RevocationList:
    """The Redis commands `libs.sessions` uses."""

    def __init__(self):
        self.keys = {}

    async def set(self, key, value, ex):
        self.keys[key] = ex

    async def exists(self, key):
        return int(key in self.keys)

    def pipeline(self, transaction):
        return self

    async def execute(self):
        return []


@pytest.fixture()
def revoked(monkeypatch) -> RevocationList:
    redis = RevocationList()
    monkeypatch.setattr(realtime_publisher, "redis", redis)
    return redis


def session_of(issued) -> str:
    token = issued.access_token.access_token
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])["sid"]


def works(client, issued) -> bool:
    """Whether a route takes this access token. The route's service is a stub,
    so a pass means the token was accepted and nothing more."""
    client.app.dependency_overrides[get_channel_service] = lambda: AsyncMock(
        get_channels=AsyncMock(return_value=[])
    )
    token = issued.access_token.access_token
    return client.get("/channels/me", headers=bearer(token)).status_code != 401


def test_a_renewed_token_belongs_to_the_same_session(revoked):
    async def scenario():
        async with world() as w:
            person, laptop = await signed_in(w)
            async with w.session() as db:
                phone = await AuthService(db).issue_session(await db.get(User, person.id))
            renewed = await rotate(w, laptop.refresh_token)
            assert session_of(renewed) == session_of(laptop) != session_of(phone)

    run(scenario())


def test_signing_out_ends_that_sessions_access_tokens_and_no_others(
    test_client, revoked, side_effects
):
    async def scenario():
        async with world() as w:
            person, laptop = await signed_in(w)
            async with w.session() as db:
                phone = await AuthService(db).issue_session(await db.get(User, person.id))
            renewed = await rotate(w, laptop.refresh_token)
            await w.call(AuthService, "revoke_session", renewed.refresh_token)
            return person, laptop, renewed, phone

    person, laptop, renewed, phone = run(scenario())
    # The earlier token of the session too, which has not expired either
    assert not works(test_client, laptop) and not works(test_client, renewed)
    assert works(test_client, phone)
    # Remembered for longer than any of its tokens can last
    assert min(revoked.keys.values()) > settings.ACCESS_TOKEN_MINUTES * 60
    [event] = side_effects.events
    assert event.user_id == str(person.id)
    assert event.metadata == {
        "action": EventAction.SESSION_REVOKED.value,
        "session_id": session_of(laptop),
    }


def test_a_detected_theft_ends_the_access_tokens_too(test_client, revoked, side_effects):
    async def scenario():
        async with world() as w:
            _, first = await signed_in(w)
            second = await rotate(w, first.refresh_token)
            await age_revocation(w, first.refresh_token, settings.REFRESH_REUSE_GRACE_SECONDS + 5)
            with pytest.raises(UnauthorizedException):
                await rotate(w, first.refresh_token)
            return second

    assert not works(test_client, run(scenario()))
    assert len(side_effects.events) == 1


def test_signing_out_twice_tells_the_gateways_once(revoked, side_effects):
    async def scenario():
        async with world() as w:
            _, laptop = await signed_in(w)
            for _ in range(3):
                await w.call(AuthService, "revoke_session", laptop.refresh_token)

    run(scenario())
    assert len(side_effects.events) == 1


def test_an_ended_session_missing_from_the_list_is_put_back(monkeypatch, side_effects):
    relisted = {}

    async def relist(redis, sessions):
        relisted.update(sessions)
        return len(sessions)

    monkeypatch.setattr("src.auth.revocations.relist", relist)

    async def scenario():
        async with world() as w:
            _, laptop = await signed_in(w, "alice")
            _, long_ago = await signed_in(w, "bob")
            _, renewed = await signed_in(w, "carol")
            # No Redis in this test, so neither sign-out reaches the list
            await w.call(AuthService, "revoke_session", laptop.refresh_token)
            await w.call(AuthService, "revoke_session", long_ago.refresh_token)
            await age_revocation(
                w, long_ago.refresh_token, settings.ACCESS_TOKEN_MINUTES * 60 + 120
            )
            # A spent token is revoked too, but its session goes on
            await rotate(w, renewed.refresh_token)
            await relist_ended_sessions(w.sessions)
            return laptop

    laptop = run(scenario())
    assert set(relisted) == {session_of(laptop)}
    [ttl] = relisted.values()
    assert ttl > settings.ACCESS_TOKEN_MINUTES * 60


def test_a_renewal_that_finishes_while_a_replay_waits_is_not_theft(side_effects):
    """On Postgres, a replay that waits for the live token's lock finds it spent
    and does not see its successor. `logout_race_probe.py` has the real race."""

    async def scenario():
        async with world() as w:
            _, first = await signed_in(w)
            await rotate(w, first.refresh_token)
            async with w.session() as db:
                service = AuthService(db)
                read, reads = service._family_head, 0

                async def missed_once(family_id):
                    nonlocal reads
                    reads += 1
                    return None if reads == 1 else await read(family_id)

                service._family_head = missed_once
                assert await service.rotate_session(first.refresh_token)

    run(scenario())
    assert side_effects.events == []


def test_signing_out_does_not_wait_for_a_redis_that_hangs(revoked, monkeypatch):
    async def hang(*events):
        await asyncio.Event().wait()

    monkeypatch.setattr(realtime_publisher, "publish", hang)
    monkeypatch.setattr(auth_service, "NOTICE_TIMEOUT_SECONDS", 0.01, raising=False)

    async def scenario():
        async with world() as w:
            _, laptop = await signed_in(w)
            async with asyncio.timeout(2):
                await w.call(AuthService, "revoke_session", laptop.refresh_token)
            assert (await row_for(w, laptop.refresh_token)).revoked_at is not None

    run(scenario())


def test_a_rotation_sweeps_that_users_expired_rows_only():
    async def scenario():
        async with world() as w:
            alice, a_session = await signed_in(w, "alice")
            bob, _ = await signed_in(w, "bob")
            async with w.session() as db:
                for owner in (alice, bob):
                    db.add(
                        RefreshToken(
                            user_id=owner.id,
                            token_hash=f"{owner.name}-dead".ljust(64, "0"),
                            expires_at=generate_timestamp(-timedelta(days=1)),
                        )
                    )
                await db.commit()
            await rotate(w, a_session.refresh_token)
            hashes = await w.scalars(select(RefreshToken.token_hash))
            assert "alice-dead".ljust(64, "0") not in hashes
            assert "bob-dead".ljust(64, "0") in hashes

    run(scenario())


# --------------------------------------------------------------------------
# The access token, at a route: no database is reached for any of these
# --------------------------------------------------------------------------


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_a_route_refuses_a_token_signed_with_another_key(test_client):
    forged = jwt.encode(
        {
            "sub": "a@example.test",
            "id": "x",
            "name": "a",
            "exp": generate_timestamp(timedelta(hours=1)),
        },
        "not-the-secret",
        algorithm=ALGORITHM,
    )
    assert test_client.get("/channels/me", headers=bearer(forged)).status_code == 401


def test_a_route_refuses_an_expired_token(test_client):
    token = run(
        create_access_token("x", "a@example.test", "a", timedelta(seconds=-5), session_id="s")
    )
    assert test_client.get("/channels/me", headers=bearer(token.access_token)).status_code == 401


def test_a_route_refuses_an_alg_none_token(test_client):
    def b64(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    claims = {"sub": "a@example.test", "id": "x", "name": "a", "sid": "s", "exp": 4102444800}
    unsigned = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(claims)}."
    assert test_client.get("/channels/me", headers=bearer(unsigned)).status_code == 401


def test_a_route_refuses_a_token_without_an_id(test_client):
    token = jwt.encode(
        {
            "sub": "a@example.test",
            "name": "a",
            "sid": "s",
            "exp": generate_timestamp(timedelta(hours=1)),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    assert test_client.get("/channels/me", headers=bearer(token)).status_code == 401


def test_a_route_refuses_a_signed_token_without_exp(test_client):
    token = jwt.encode(
        {"sub": "a@example.test", "id": "x", "name": "a", "sid": "s"},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    assert test_client.get("/channels/me", headers=bearer(token)).status_code == 401


def test_a_route_refuses_a_token_that_names_no_session(test_client):
    # Signing out could never end it
    token = run(create_access_token("x", "a@example.test", "a"))
    assert test_client.get("/channels/me", headers=bearer(token.access_token)).status_code == 401


def test_a_route_without_a_token_is_401(test_client):
    response = test_client.get("/channels/me")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
