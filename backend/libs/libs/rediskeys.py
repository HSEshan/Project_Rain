class RediKeys:
    @staticmethod
    def user_channels(user_id: str) -> str:
        return f"user:{user_id}:channels"

    @staticmethod
    def channel_voice_members(channel_id: str) -> str:
        """Users currently connected to a voice channel's SFU room.

        Written by rest_api on voice join/leave. It is a cache of what LiveKit
        knows, kept so that a client can render "who is in here" without
        connecting to the room first.
        """
        return f"channel:{channel_id}:voice_members"

    @staticmethod
    def rate_limit(rule: str, identity: str) -> str:
        return f"ratelimit:{rule}:{identity}"

    @staticmethod
    def revoked_session(session_id: str) -> str:
        """Present while an ended session may still have a live access token."""
        return f"revoked_session:{session_id}"
