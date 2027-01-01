"""The demo reset against somebody using the demo at the same moment. Postgres only."""

import asyncio
import os
from unittest.mock import AsyncMock

import pytest
from libs.db import ChannelType, Guild, Message
from sqlalchemy import select
from src.auth.utils import CurrentUser
from src.channel.repository import ChannelRepository
from src.channel.schemas import GuildChannelCreate
from src.channel.service import ChannelService
from src.demo import seed
from src.message.schemas import MessageEdit
from src.message.service import MessageService
from src.utils.exceptions import NotFoundException
from tests.service_db import run, side_effects
from tests.test_membership_races_postgres import scratch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"), reason="requires TEST_POSTGRES_URL"
)


@pytest.mark.parametrize("where", ["visitor's guild", "demo guild"])
def test_an_edit_during_the_reset_waits_instead_of_deadlocking(where, side_effects, monkeypatch):
    monkeypatch.setattr(seed, "get_password_hash", AsyncMock(return_value="x"))

    async def scenario():
        async with scratch() as world:
            async with world.session() as db, db.begin():
                account = await seed.reset_demo_state(db)
            demo = CurrentUser(id=str(account.id), name=account.username, email=account.email)
            if where == "demo guild":
                guild_id = (await world.scalar(select(Guild))).id
                channel = await world.call(
                    ChannelService,
                    "create_guild_channel",
                    demo,
                    str(guild_id),
                    GuildChannelCreate(name="extra", type=ChannelType.GUILD_TEXT),
                )
                # Clearing it writes the guild's row late in the reset
                async with world.session() as db, db.begin():
                    (await db.get(Guild, guild_id)).icon_key = "guild-icons/x.webp"
            else:
                guild_id = await world.guild(demo, "Visitor guild")
                channel = next(
                    c
                    for c in await world.guild_channels(guild_id)
                    if c.type == ChannelType.GUILD_TEXT
                )
            async with world.session() as db, db.begin():
                message = Message(
                    content="hi", sender_id=demo.id, channel_id=channel.id, seq=1, change_seq=1
                )
                db.add(message)
                await db.flush()
                message_id = str(message.id)

            erased = asyncio.Event()
            erase = ChannelRepository.erase_channels

            async def erase_slowly(db, channel_ids):
                await erase(db, channel_ids)
                if channel_ids:
                    erased.set()
                    await asyncio.sleep(0.5)

            monkeypatch.setattr(ChannelRepository, "erase_channels", staticmethod(erase_slowly))

            async def reset():
                async with world.session() as db, db.begin():
                    await seed.reset_demo_state(db, [])

            async def edit():
                await erased.wait()
                await world.call(
                    MessageService, "edit_message", demo, message_id, MessageEdit(content="late")
                )

            done = await asyncio.wait_for(
                asyncio.gather(reset(), edit(), return_exceptions=True), 20
            )
            assert done[0] is None
            assert isinstance(done[1], NotFoundException)

    run(scenario())
