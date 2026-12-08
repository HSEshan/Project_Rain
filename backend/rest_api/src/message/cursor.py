"""The page cursor for message history.

Opaque on purpose. The client gets a string from one page and hands it back
for the next, and never learns what is inside. It holds the oldest message's
`seq`, so the next page is `seq < cursor`. Until Phase 26 A3 it held
`(created_at, id)` instead, and because no client ever parsed it, that change
needed no client release.

Not a secret and not signed: forging one only moves where your own page starts
in a channel you are already allowed to read. The membership check is what
guards the channel, not this.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from src.utils.exceptions import BadRequestException

INVALID = "That page cursor is not valid. Load the conversation again."


@dataclass(frozen=True)
class LegacyCursor:
    """A cursor from before A3, still held by tabs opened before that deploy.

    The service turns it into a seq. Remove one deploy after A3 (tasks.md
    Phase 26, "A3 contract").
    """

    created_at: datetime
    message_id: str


def encode_cursor(seq: int) -> str:
    raw = json.dumps({"s": seq}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int | LegacyCursor:
    """The seq a cursor names, or a legacy cursor. 400 for anything else."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if "s" in data:
            seq = data["s"]
            # bool is an int to Python, and is not a position
            if type(seq) is not int or seq < 1:
                raise ValueError
            return seq
        return LegacyCursor(
            created_at=datetime.fromisoformat(data["t"]),
            message_id=str(uuid.UUID(data["i"])),
        )
    except (binascii.Error, ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise BadRequestException(INVALID)
