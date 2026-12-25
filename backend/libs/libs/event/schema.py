from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator


def get_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def generate_id() -> str:
    return str(uuid4())


class EventType(str, Enum):
    MESSAGE = "message"
    CALL = "call"
    NOTIFICATION = "notification"
    FRIEND_REQUEST = "friend_request"
    # Someone joined or left a voice channel. Addressed to that channel, so it
    # fans out to its members exactly like a message. The audio itself never
    # touches this pipeline; that is the SFU's job.
    VOICE_STATE = "voice_state"
    # A message already in the channel was edited or deleted. Its own type rather
    # than `message`, which every consumer takes to mean "append this". Published
    # by rest_api only: a client frame can only ever become a `message`.
    MESSAGE_UPDATE = "message_update"


class TargetType(str, Enum):
    """What kind of thing an event is addressed to.

    USER goes out on `u:{id}`, CHANNEL on `ch:{id}` (`libs.event.bus`).

    Adding a third member (GUILD is the likely one) is the point of the exercise:
    a guild-wide event is neither channel- nor single-user-addressed, and today
    it has to be faked by publishing one user-addressed event per member.
    """

    USER = "user"
    CHANNEL = "channel"


class EventAction(str, Enum):
    """Values for `Event.metadata["action"]`.

    User-addressed events all look alike on the wire, so the action tells the
    gateway and the client what actually happened.
    """

    FRIEND_REQUEST_RECEIVED = "friend_request_received"
    FRIEND_REQUEST_ACCEPTED = "friend_request_accepted"
    # The recipient's friends or friend requests changed in a way the other
    # actions do not describe: a request they sent or declined, or one they
    # accepted, seen from their other tabs. No payload; the client refetches.
    FRIENDS_CHANGED = "friends_changed"
    GUILD_INVITE_RECEIVED = "guild_invite_received"
    # An invite this user was holding is gone — declined here or in another tab.
    # Not a membership change, so it does not carry CHANNELS_CHANGED_FLAG.
    GUILD_INVITE_REMOVED = "guild_invite_removed"
    # Nothing to show the user beyond "your channels changed"
    CHANNELS_CHANGED = "channels_changed"
    # A group DM this user is already in was renamed, or gained or lost a
    # member. Deliberately *not* carrying CHANNELS_CHANGED_FLAG: the recipient's
    # own membership did not change, so neither the gateway's routing nor the
    # client's channel list needs rebuilding. Only that channel's name and
    # member list are stale.
    GROUP_DM_UPDATED = "group_dm_updated"
    # A guild this user is in changed name, roster or roles. Also not a
    # membership change for the recipient, for the same reason as above: what
    # is stale is the guild row and its member list.
    GUILD_UPDATED = "guild_updated"
    # Someone the recipient shares a channel with changed their avatar.
    # `metadata.user_id` and `metadata.avatar_url` (null when cleared) are the
    # whole update, so the client patches one row rather than refetching.
    USER_UPDATED = "user_updated"
    # The recipient read a channel in another tab or device. Carries
    # `channel_id` and `last_read_seq`, so every tab clears the same unread mark.
    # Only ever sent to the reader themselves.
    READ_STATE_UPDATED = "read_state_updated"
    # This socket is sending too fast. Written straight to it by the gateway and
    # never published, so it does not reach any other connection.
    RATE_LIMITED = "rate_limited"
    # A session of the recipient's has ended (signed out, or a stolen refresh
    # token was noticed). For the gateway, which closes the sockets opened by
    # `metadata.session_id` and passes nothing on to the client.
    SESSION_REVOKED = "session_revoked"
    MESSAGE_EDITED = "message_edited"
    MESSAGE_DELETED = "message_deleted"
    VOICE_JOINED = "voice_joined"
    VOICE_LEFT = "voice_left"


# Metadata flag, set alongside any action that changed the recipient's channel
# membership. The gateway re-reads its mapping and the client refetches; the
# action says *what* happened, this says *what the receiver must reload*.
CHANNELS_CHANGED_FLAG = "channels_changed"

# Metadata on `message` and `message_update` events: the message's position in
# its channel, and the number this change took (equal to it on creation). A
# client that holds every change up to N and receives N+1 is up to date; one
# that receives anything later has missed something and asks
# `GET /channels/{id}/changes?after=N`. See `libs.db.sequence`.
SEQ_KEY = "seq"
CHANGE_SEQ_KEY = "change_seq"


class Event(BaseModel):
    """One thing that happened, on its way to whoever needs to hear about it.

    The producer states who it is for. Nothing is inferred from the event type.
    """

    event_id: str = Field(default_factory=generate_id)
    event_type: EventType
    sender_id: str
    target_type: TargetType
    # A user id or a channel id, by `target_type`
    target_id: str
    text: str
    metadata: Optional[dict] = None
    timestamp: str = Field(default_factory=get_timestamp)

    @field_validator("sender_id", "target_id")
    @classmethod
    def validate_ids(cls, v: str) -> str:
        try:
            UUID(v, version=4)
        except ValueError:
            raise ValueError(f"Invalid UUID: {v}")
        return v

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, v: str) -> str:
        try:
            datetime.fromisoformat(v)
        except Exception:
            raise ValueError(f"Invalid ISO8601 timestamp: {v}")
        return v

    @property
    def channel_id(self) -> str:
        """The target, asserting it is a channel.

        Persistence and channel fan-out call this instead of reading the raw id,
        so routing a user-addressed event into a channel path fails loudly
        rather than writing a message row whose `channel_id` is a user id.
        """
        if self.target_type is not TargetType.CHANNEL:
            raise ValueError(
                f"Event {self.event_id} is addressed to {self.target_type}, not a channel"
            )
        return self.target_id

    @property
    def user_id(self) -> str:
        """The target, asserting it is a user."""
        if self.target_type is not TargetType.USER:
            raise ValueError(
                f"Event {self.event_id} is addressed to {self.target_type}, not a user"
            )
        return self.target_id
