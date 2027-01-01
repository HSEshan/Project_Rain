import asyncio
import io
import struct
import threading
import time
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import UploadFile
from PIL import Image
from src.media import service, storage
from src.media.images import ImageKind, process_image
from src.utils.exceptions import UnsupportedMediaTypeException


def photo():
    out = io.BytesIO()
    Image.new("RGB", (640, 480)).save(out, "JPEG")
    return out.getvalue()


@pytest.mark.parametrize("backend", ["local", "s3"])
@pytest.mark.parametrize("operation", ["put", "delete"])
def test_storage_setup_runs_off_loop(tmp_path, monkeypatch, backend, operation):
    threads = []
    if backend == "local":
        store = storage.LocalStorage(str(tmp_path))
        resolve = store._path

        def path(key):
            threads.append(threading.get_ident())
            return resolve(key)

        monkeypatch.setattr(store, "_path", path)
    else:
        store = storage.S3Storage("test", None)

        def client():
            threads.append(threading.get_ident())
            return Mock()

        monkeypatch.setattr(store, "_s3", client)

    if operation == "put":
        asyncio.run(store.put("a.webp", b"data", "image/webp"))
    else:
        asyncio.run(store.delete("a.webp"))
    assert threads and threading.get_ident() not in threads


@pytest.mark.parametrize("cancel_twice", [False, True])
def test_cancelled_upload_removes_late_write(tmp_path, monkeypatch, cancel_twice):
    store = storage.LocalStorage(str(tmp_path))
    monkeypatch.setattr(service, "get_storage", lambda: store)
    monkeypatch.setattr(storage, "get_storage", lambda: store)
    write = store._write
    release = threading.Event()

    async def scenario():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()

        def delayed_write(path, data):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            write(path, data)

        monkeypatch.setattr(store, "_write", delayed_write)
        upload = UploadFile(io.BytesIO(photo()))
        task = asyncio.create_task(service.store_image(upload, ImageKind.AVATAR, "avatars"))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        if cancel_twice:
            await asyncio.sleep(0)
            task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())  # Also waits for executor threads to finish.
    assert not list(tmp_path.rglob("*.webp"))


def test_unrotated_photo_does_not_copy_full_bitmap(monkeypatch):
    raw = photo()
    copies = []
    original = Image.Image.copy

    def copy(image):
        copies.append(image.size)
        return original(image)

    monkeypatch.setattr(Image.Image, "copy", copy)
    process_image(raw, ImageKind.AVATAR)
    assert (640, 480) not in copies


def test_images_are_decoded_one_at_a_time(monkeypatch):
    """Also after a cancelled request, whose decode carries on regardless."""
    store = Mock(put=AsyncMock(), delete=AsyncMock())
    monkeypatch.setattr(service, "get_storage", lambda: store)
    monkeypatch.setattr(storage, "get_storage", lambda: store)
    guard = threading.Lock()
    running = peak = done = 0

    def slow(raw, kind):
        nonlocal running, peak, done
        with guard:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with guard:
            running -= 1
            done += 1
        return process_image(raw, kind)

    monkeypatch.setattr(service, "process_image", slow)

    async def scenario():
        def upload():
            return asyncio.create_task(
                service.store_image(UploadFile(io.BytesIO(photo())), ImageKind.ATTACHMENT, "a")
            )

        first = upload()
        await asyncio.sleep(0.02)
        first.cancel()
        results = await asyncio.gather(first, *(upload() for _ in range(4)), return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert all(isinstance(r, tuple) for r in results[1:])

    asyncio.run(scenario())
    assert (peak, done) == (1, 5)


@pytest.mark.parametrize("error", [SyntaxError, ValueError, TypeError, struct.error, OSError])
def test_a_damaged_file_is_refused_whatever_the_decoder_raises(monkeypatch, error):
    monkeypatch.setattr("src.media.images.Image.open", Mock(side_effect=error("bad")))
    with pytest.raises(UnsupportedMediaTypeException):
        process_image(b"x", ImageKind.AVATAR)


def test_failed_put_removes_object_if_storage_already_saved_it(tmp_path, monkeypatch):
    store = storage.LocalStorage(str(tmp_path))
    monkeypatch.setattr(service, "get_storage", lambda: store)
    monkeypatch.setattr(storage, "get_storage", lambda: store)
    put = store.put

    async def lose_response(key, data, content_type):
        await put(key, data, content_type)
        raise TimeoutError("lost response")

    monkeypatch.setattr(store, "put", lose_response)
    with pytest.raises(TimeoutError, match="lost response"):
        asyncio.run(service.store_image(UploadFile(io.BytesIO(photo())), ImageKind.AVATAR, "a"))
    assert not list(tmp_path.rglob("*.webp"))
