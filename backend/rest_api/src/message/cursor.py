"""The page cursor for message history.

Opaque on purpose. The client gets a string from one page and hands it back
for the next, and never learns what is inside. Today it holds the oldest
message's `(created_at, id)`; Phase 26 A3 changes it to a sequence number, and
because no client ever parsed it, that change needs no client release.

Not a secret and not signed: forging one only moves where your own page starts
in a channel you are already allowed to read. The membership check is what
guards the channel, not this.
"""

import base64
import binascii
import json
import uuid
from datetime import datetime

from src.utils.exceptions import BadRequestException

INVALID = "That page cursor is not valid. Load the conversation again."


def encode_cursor(created_at: datetime, message_id: str) -> str:
    raw = json.dumps(
        {"t": created_at.isoformat(), "i": str(message_id)}, separators=(",", ":")
    )
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    """The `(created_at, id)` a cursor names. 400 for anything that is not one."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        created_at = datetime.fromisoformat(data["t"])
        message_id = str(uuid.UUID(data["i"]))
    except (binascii.Error, ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise BadRequestException(INVALID)
    return created_at, message_id
