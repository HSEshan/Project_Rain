from datetime import timedelta
from unittest.mock import AsyncMock, patch

from libs.db import Attachment, generate_id, generate_timestamp
from sqlalchemy import select
from src.jobs import runner
from src.media import service
from tests.service_db import run, world


def test_failed_batch_retries_next_run_without_starving_later_files():
    async def scenario():
        async with world() as w:
            user = await w.user("alice")
            ids = sorted(generate_id() for _ in range(3))
            async with w.session() as db, db.begin():
                for id_, key in zip(ids, ["a", "b", "c"]):
                    db.add(
                        Attachment(
                            id=id_,
                            uploader_id=user.id,
                            key=key,
                            content_type="image/png",
                            width=1,
                            height=1,
                            size_bytes=1,
                            created_at=generate_timestamp(-timedelta(hours=2)),
                        )
                    )

            store = AsyncMock()
            store.delete.side_effect = [OSError(), OSError(), None]
            with (
                patch.object(service, "SWEEP_BATCH", 2),
                patch.object(service, "logger") as log,
                patch.object(service, "get_storage", return_value=store),
            ):
                assert await runner.sweep_orphaned_attachments(w.sessions) == 1
                remaining = select(Attachment.key).order_by(Attachment.id)
                assert await w.scalars(remaining) == ["a", "b"]
                assert [c.kwargs["key"] for c in log.exception.call_args_list] == ["a", "b"]
                assert [c.kwargs["count"] for c in log.info.call_args_list] == [0, 1]
                assert store.delete.await_count == 3
                store.delete.side_effect = None
                assert await runner.sweep_orphaned_attachments(w.sessions) == 2
                assert await w.scalars(select(Attachment.key)) == []

    run(scenario())
