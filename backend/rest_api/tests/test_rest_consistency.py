from unittest.mock import AsyncMock, patch

import pytest
from libs.db import FriendRequest, Friendship, User
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.friendship.service import FriendshipService
from src.media.images import ProcessedImage
from src.media.service import MediaService
from src.user.service import UserService
from src.utils.exceptions import AlreadyExistsException
from tests.service_db import run, side_effects, world  # noqa: F401


def test_accept_during_repeat_request(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            a, b = await w.user("alice"), await w.user("bob")
            pending = await w.call(FriendshipService, "create_friend_request", a, b.name)
            async with w.session() as db:
                execute = db.execute
                accepted = False

                async def interleave(query):
                    nonlocal accepted
                    result = await execute(query)
                    # Simulate a commit after the first relationship read,
                    # regardless of which table the repeat request checks first.
                    entity = query.column_descriptions[0]["entity"]
                    if not accepted and entity in (FriendRequest, Friendship):
                        await w.call(FriendshipService, "accept_friend_request", b, pending.id)
                        accepted = True
                    return result

                monkeypatch.setattr(db, "execute", interleave)
                with pytest.raises(AlreadyExistsException):
                    await FriendshipService(db).create_friend_request(a, b.name)
                assert accepted
            assert await w.scalar(select(Friendship)) is not None
            assert await w.scalar(select(FriendRequest)) is None

    run(scenario())


def test_avatar_replacement_locks_owner_before_reading_key(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            owner = await w.user("alice")
            monkeypatch.setattr("src.user.service.delete_quietly", side_effects.delete_quietly)
            async with w.session() as db:
                with patch.object(db, "execute", wraps=db.execute) as execute:
                    await UserService(db)._swap_avatar(owner.id, "first")
                assert "FOR UPDATE" in str(execute.await_args_list[0].args[0])
            assert side_effects.deleted_keys == []
            await w.call(UserService, "_swap_avatar", owner.id, "second")
            await w.call(UserService, "clear_avatar", owner.id)
            await w.call(UserService, "clear_avatar", owner.id)
            assert side_effects.deleted_keys == ["first", "second"]

    run(scenario())


def test_avatar_cleanup_before_audience_failure(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            owner = await w.user("alice")
            monkeypatch.setattr("src.user.service.delete_quietly", side_effects.delete_quietly)
            await w.call(UserService, "_swap_avatar", owner.id, "old")
            with patch.object(UserService, "_people_who_see", side_effect=RuntimeError):
                with pytest.raises(RuntimeError):
                    await w.call(UserService, "_swap_avatar", owner.id, "new")
            assert await w.scalar(select(User.avatar_key)) == "new"
            assert side_effects.deleted_keys == ["old"]

    run(scenario())


@pytest.mark.parametrize("avatar", [True, False])
def test_failed_flush_removes_new_image(avatar, side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            owner = await w.user("alice")
            module = "src.user.service" if avatar else "src.media.service"
            stored = ("new", ProcessedImage(b"x", 1, 1))
            monkeypatch.setattr(module + ".store_image", AsyncMock(return_value=stored))
            monkeypatch.setattr("src.media.storage.get_storage", lambda: side_effects)
            async with w.session() as db:
                failure = IntegrityError("write", {}, Exception())
                with patch.object(db.sync_session, "flush", side_effect=failure):
                    with pytest.raises(IntegrityError):
                        if avatar:
                            await UserService(db).set_avatar(owner.id, None)
                        else:
                            await MediaService(db).upload_attachment(owner, None)
            assert side_effects.deleted_keys == ["new"]

    run(scenario())


@pytest.mark.xfail(strict=True, reason="Avatar notifications can arrive in reverse commit order")
def test_avatar_event_after_concurrent_clear(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            owner = await w.user("alice")
            monkeypatch.setattr("src.user.service.delete_quietly", side_effects.delete_quietly)
            async with w.session() as db:
                service = UserService(db)
                audience = service._people_who_see

                async def clear_before_publish(user_id):
                    await w.call(UserService, "clear_avatar", user_id)
                    return await audience(user_id)

                monkeypatch.setattr(service, "_people_who_see", clear_before_publish)
                await service._swap_avatar(owner.id, "first")
            assert await w.scalar(select(User.avatar_key)) is None
            assert side_effects.deleted_keys == ["first"]
            assert side_effects.events[-1].metadata["avatar_url"] is None

    run(scenario())


def test_uncertain_commit_keeps_uploaded_file(side_effects, monkeypatch):
    async def scenario():
        async with world() as w:
            owner = await w.user("alice")
            monkeypatch.setattr("src.media.storage.get_storage", lambda: side_effects)
            async with w.session() as db:
                # Lose the acknowledgement after the database accepted the write.
                from sqlalchemy import event

                def lost_ack(session):
                    raise ConnectionError

                event.listen(db.sync_session, "after_commit", lost_ack)
                with pytest.raises(ConnectionError):
                    await UserService(db)._swap_avatar(owner.id, "new")
            assert await w.scalar(select(User.avatar_key)) == "new"
            assert side_effects.deleted_keys == []

    run(scenario())
