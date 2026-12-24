"""Uploads: read within a limit, re-encode, store, record.

Avatars and guild icons live on their owner's row (`User.avatar_key`,
`Guild.icon_key`) and are handled by the user and guild services, which call
`store_image` here. Message attachments have a table of their own and are
handled entirely in this module, because an attachment exists before the
message that will carry it (see `libs.db.models.attachment`).
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import timedelta

import structlog
from fastapi import Depends, UploadFile
from libs.db import Attachment, generate_id, generate_timestamp
from libs.media import PENDING_DELETE
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from src.auth.utils import CurrentUser
from src.core.config import settings
from src.database.core import get_db
from src.database.service import BaseService
from src.media.images import ImageKind, ProcessedImage, process_image
from libs.db.changes import AttachmentResponse
from src.media.storage import delete_quietly, get_storage
from src.utils.exceptions import PayloadTooLargeException

logger = structlog.get_logger()

# An upload nobody attached to a message within this long is abandoned: the
# composer was closed, the tab crashed, or the message it belonged to was
# deleted. Long enough that nobody loses an image they are still typing under.
ORPHAN_AFTER = timedelta(hours=1)
# The hourly job advances by rows selected, including failed deletions.
SWEEP_BATCH = 50

_READ_CHUNK = 64 * 1024

# One image at a time. A file of a few kilobytes may decode to 40 megapixels,
# which takes up to 400 MB while it is converted: four at once would exhaust a
# 2 GB server. A thread of its own rather than a semaphore, because a cancelled
# request cannot stop a decode that has started, and the limit must still hold.
_DECODER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="image")


async def read_upload(upload: UploadFile) -> bytes:
    """The file's bytes, refusing as soon as it passes the limit.

    Read in chunks rather than all at once, so an oversized body is abandoned at
    the limit instead of being held in memory first. The edge has its own,
    slightly larger body limit; this is the one that produces a sentence.
    """
    limit = settings.MAX_UPLOAD_BYTES
    chunks: list[bytes] = []
    size = 0
    while chunk := await upload.read(_READ_CHUNK):
        size += len(chunk)
        if size > limit:
            raise PayloadTooLargeException(
                f"Images must be {limit // (1024 * 1024)} MB or smaller"
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def store_image(
    upload: UploadFile, kind: ImageKind, prefix: str
) -> tuple[str, ProcessedImage]:
    """Validate and store one image. Returns its new key and what was written.

    Stored *before* the caller's transaction commits, so a failed commit leaves
    an unreferenced object behind. That costs a few kilobytes; the opposite
    order would briefly reference an object that does not exist yet.
    """
    raw = await read_upload(upload)
    # Decoding and encoding is CPU work measured in tens of milliseconds for a
    # large photo; in the event loop it would stall every other request.
    image = await asyncio.get_running_loop().run_in_executor(
        _DECODER, process_image, raw, kind
    )
    key = f"{prefix}/{generate_id()}.{image.extension}"
    # Cancelling the request cannot stop a worker already writing the file.
    # Wait for it before deleting, or a late rename can recreate the object.
    write = asyncio.create_task(get_storage().put(key, image.data, image.content_type))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        async def cleanup():
            await asyncio.gather(write, return_exceptions=True)
            await delete_quietly([key])

        pending = asyncio.create_task(cleanup())
        while not pending.done():
            try:
                await asyncio.shield(pending)
            except asyncio.CancelledError:
                # Another cancellation must not interrupt cleanup either.
                continue
        pending.result()
        raise
    return key, image


@asynccontextmanager
async def record_upload(db: AsyncSession, key: str | None):
    """Discard the new object only while we know commit has not started."""
    committing = False
    try:
        async with db.begin():
            yield
            await db.flush()
            # A connection loss during commit has an unknown outcome.
            committing = True
    except BaseException:
        if not committing and key is not None:
            await delete_quietly([key])
        raise


class MediaService(BaseService):
    async def upload_attachment(
        self, user: CurrentUser, upload: UploadFile
    ) -> AttachmentResponse:
        key, image = await store_image(
            upload, ImageKind.ATTACHMENT, f"attachments/{user.id}"
        )
        attachment = Attachment(
            id=generate_id(),
            uploader_id=user.id,
            key=key,
            content_type=image.content_type,
            size_bytes=len(image.data),
            width=image.width,
            height=image.height,
        )
        async with record_upload(self.db, key):
            self.db.add(attachment)
        return AttachmentResponse.from_row(attachment)

    next_after: str | None = None

    async def sweep_orphans(self, after: str | None = None) -> int:
        """Reserve one batch, then remove only files storage confirms gone."""
        cutoff = generate_timestamp(-ORPHAN_AFTER)
        query = select(Attachment).where(
            Attachment.message_id.is_(None),
            or_(Attachment.created_at < cutoff, Attachment.position == PENDING_DELETE),
        )
        if after is not None:
            query = query.where(Attachment.id > after)

        # Commit the reservation before touching storage. The gateway's
        # conditional UPDATE waits for this lock and rejects reserved rows.
        async with self.db.begin():
            result = await self.db.execute(
                query.order_by(Attachment.id)
                .limit(SWEEP_BATCH)
                .with_for_update(skip_locked=True)
            )
            orphans = result.scalars().all()
            ids = [str(row.id) for row in orphans]
            for row in orphans:
                row.position = PENDING_DELETE

        self.next_after = ids[-1] if len(ids) == SWEEP_BATCH else None
        swept = await self.delete_reserved(ids)
        if ids:
            logger.info("Swept orphaned attachments", count=swept)
        return swept

    async def delete_reserved(self, ids: list[str]) -> int:
        if not ids:
            return 0
        storage = get_storage()
        swept = 0
        async with self.db.begin():
            result = await self.db.execute(
                select(Attachment)
                .where(
                    Attachment.id.in_(ids),
                    Attachment.message_id.is_(None),
                    Attachment.position == PENDING_DELETE,
                )
                .with_for_update(skip_locked=True)
            )
            for row in result.scalars().all():
                try:
                    await storage.delete(row.key)
                except Exception:
                    logger.exception("Failed to delete stored object", key=row.key)
                    continue
                await self.db.delete(row)
                swept += 1
        return swept


def get_media_service(db: AsyncSession = Depends(get_db)) -> MediaService:
    return MediaService(db)

