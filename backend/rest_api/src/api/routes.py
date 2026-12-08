from fastapi import APIRouter
from src.auth.routes import router as auth_router
from src.channel.routes import router as channel_router
from src.demo.routes import router as demo_router
from src.friendship.routes import router as friendship_router
from src.guild.routes import invite_router
from src.guild.routes import router as guild_router
from src.media.routes import router as media_router
from src.message.routes import channel_messages_router
from src.message.routes import router as message_router
from src.user.routes import router as user_router
from src.voice.routes import router as voice_router
from src.voice.routes import webhook_router as voice_webhook_router

master_router = APIRouter()

master_router.include_router(auth_router)
master_router.include_router(guild_router)
master_router.include_router(invite_router)
master_router.include_router(friendship_router)
master_router.include_router(channel_router)
master_router.include_router(message_router)
master_router.include_router(channel_messages_router)
master_router.include_router(user_router)
master_router.include_router(media_router)
# Public and tokenless. Returns a token for one server-chosen account, and
# only while DEMO_ENABLED is set.
master_router.include_router(demo_router)
# Voice shares the /channels prefix but is its own module: it talks to the SFU,
# not to the database beyond an authz check.
master_router.include_router(voice_router)
# Called by the LiveKit container, not by a browser. Signature-authenticated.
master_router.include_router(voice_webhook_router)
