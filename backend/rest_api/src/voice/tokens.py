"""LiveKit access tokens.

A LiveKit access token is an HS256 JWT signed with the API secret, carrying a
`video` grant that says which room the bearer may join and what they may do
there. We already sign our own JWTs with PyJWT, so minting one here
costs nothing and keeps the LiveKit SDK (and its dependency tree) out of the
image. The claim shape is LiveKit's, not ours — do not "tidy" the camelCase
keys, the server matches them literally.

Identity is the user id: LiveKit enforces one connection per identity per room,
which is exactly the semantics we want for a voice channel. The username rides
along in `name` so other participants can render it without a lookup.
"""

import json
from datetime import datetime, timedelta, timezone

import jwt
from src.core.config import settings


def token_ttl() -> timedelta:
    """The configured join-token lifetime (`LIVEKIT_TOKEN_TTL_SECONDS`, 10 minutes by default)."""
    return timedelta(seconds=settings.LIVEKIT_TOKEN_TTL_SECONDS)


def create_join_token(
    *,
    api_key: str,
    api_secret: str,
    room: str,
    user_id: str,
    username: str,
    may_share_screen: bool = True,
    ttl: timedelta | None = None,
) -> str:
    if ttl is None:
        ttl = token_ttl()
    # Everything a member may publish, enforced by LiveKit, so a modified client
    # cannot publish anything else. `screen_share_audio` is the sound of a shared
    # tab or screen, a track of its own.
    sources = ["microphone", "camera"]
    if may_share_screen:
        sources += ["screen_share", "screen_share_audio"]
    now = datetime.now(timezone.utc)
    claims = {
        "iss": api_key,
        "sub": user_id,
        "nbf": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
        "name": username,
        "metadata": json.dumps({"username": username}),
        "video": {
            "room": room,
            "roomJoin": True,
            "canSubscribe": True,
            "canPublish": True,
            "canPublishData": True,
            "canPublishSources": sources,
        },
    }
    return jwt.encode(payload=claims, key=api_secret, algorithm="HS256")
