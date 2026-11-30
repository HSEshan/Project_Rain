"""An upload through the real HTTP route: multipart parsing, then Pillow.

`test_images.py` checks `process_image` directly. This sends a real multipart
body to `POST /uploads/attachments`, so python-multipart, FastAPI's `UploadFile`
handling, `read_upload` and `store_image` all run for real. Only the signed-in
user, the database row and the storage backend are replaced.
"""

import io

import pytest
from fastapi import UploadFile
from PIL import Image
from src.auth.utils import CurrentUser, get_current_user
from src.media import service as media_service_module
from src.media.images import ImageKind
from src.media.schemas import AttachmentResponse
from src.media.service import get_media_service, store_image
from tests.conftest import override_dependency


class MemoryStorage:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)


class NoDatabaseMediaService:
    """The real store path, without the Attachment row and the orphan sweep."""

    async def upload_attachment(self, user: CurrentUser, upload: UploadFile):
        key, image = await store_image(
            upload, ImageKind.ATTACHMENT, f"attachments/{user.id}"
        )
        return AttachmentResponse(
            id="1",
            url=key,
            content_type=image.content_type,
            width=image.width,
            height=image.height,
            size_bytes=len(image.data),
        )


@pytest.fixture()
def storage(monkeypatch, test_client):
    store = MemoryStorage()
    monkeypatch.setattr(media_service_module, "get_storage", lambda: store)
    override_dependency(
        get_current_user, lambda: CurrentUser(email="a@example.com", name="a", id="7")
    )
    override_dependency(get_media_service, lambda: NoDatabaseMediaService())
    return store


def encode(fmt: str, size=(64, 48)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(out, fmt)
    return out.getvalue()


def upload(client, data: bytes, filename: str, content_type: str):
    return client.post(
        "/uploads/attachments",
        files={"file": (filename, data, content_type)},
        headers={"Authorization": "Bearer unused"},
    )


@pytest.mark.parametrize(
    "fmt,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")]
)
def test_allowed_format_is_stored_as_webp(test_client, storage, fmt, mime):
    response = upload(test_client, encode(fmt), f"pic.{fmt.lower()}", mime)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["width"], body["height"]) == (64, 48)
    assert body["content_type"] == "image/webp"
    [(data, content_type)] = storage.objects.values()
    assert content_type == "image/webp"
    assert Image.open(io.BytesIO(data)).format == "WEBP"


@pytest.mark.parametrize("fmt", ["BMP", "TIFF"])
def test_disallowed_format_is_refused_even_when_labelled_png(test_client, storage, fmt):
    response = upload(test_client, encode(fmt), "pic.png", "image/png")
    assert response.status_code == 415, response.text
    assert storage.objects == {}
