"""The page cursor for message history.

Opaque on purpose. The client gets a string from one page and hands it back
for the next, and never learns what is inside. It holds the oldest message's
`seq`, so the next page is `seq < cursor`. It held `(created_at, id)` before
Phase 26 A3, and because no client ever parsed it, that change needed no
client release.

Not a secret and not signed: forging one only moves where your own page starts
in a channel you are already allowed to read. The membership check is what
guards the channel, not this.
"""

import base64
import binascii
import json

from src.utils.exceptions import BadRequestException

INVALID = "That page cursor is not valid. Load the conversation again."

# `messages.seq` is a BIGINT. A larger number is refused by the driver, which
# would surface as a 500 rather than as a bad cursor.
MAX_SEQ = 2**63 - 1


def encode_cursor(seq: int) -> str:
    raw = json.dumps({"s": seq}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    """The seq a cursor names. 400 for anything that is not one."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        seq = json.loads(raw)["s"]
        # bool is an int to Python, and is not a position
        if type(seq) is not int or not 1 <= seq <= MAX_SEQ:
            raise ValueError
    except (binascii.Error, ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise BadRequestException(INVALID)
    return seq
