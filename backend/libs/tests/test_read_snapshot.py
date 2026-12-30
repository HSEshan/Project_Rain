import unittest

try:
    import aiosqlite
    from libs.db import Base, ChannelMember, Message, generate_id
    from libs.db.conversations import get_read_states
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
except ModuleNotFoundError as exc:
    if exc.name not in {"sqlalchemy", "aiosqlite"}:
        raise
    raise unittest.SkipTest("needs the db extra and aiosqlite") from exc


class ReadSnapshot(unittest.IsolatedAsyncioTestCase):
    async def test_first_post_between_reads_cannot_count_ahead_of_newest(self):
        engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(engine.dispose)
        engine.sync_engine.dialect.supports_native_uuid = True
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        user, channel = generate_id(), generate_id()
        async with AsyncSession(engine) as db:
            self.assertEqual(await get_read_states(db, user), [])
            db.add(ChannelMember(user_id=user, channel_id=channel, last_read_seq=0))
            await db.commit()

            # Make the first message visible just after the newest query.
            class Reader:
                posted = False

                async def execute(self, query, params):
                    result = await db.execute(query, params)
                    if not self.posted and "messages" in str(query):
                        self.posted = True
                        db.add(
                            Message(
                                channel_id=channel,
                                sender_id=generate_id(),
                                content="hi",
                                seq=1,
                                change_seq=1,
                            )
                        )
                        await db.commit()
                    return result

            reader = Reader()
            (first,) = await get_read_states(reader, user)
            self.assertTrue(reader.posted)
            self.assertEqual((first["last_message_seq"], first["unread_count"]), (0, 0))
            (later,) = await get_read_states(db, user)
            self.assertEqual((later["last_message_seq"], later["unread_count"]), (1, 1))
