import secrets

import bcrypt
from src.core.config import settings
from src.utils.aiowrapper import aio

# bcrypt only reads the first 72 bytes of a secret. passlib (which this module
# used until 2026-12) cut longer secrets to 72 bytes silently, so every stored
# hash was made from at most 72 bytes. bcrypt >= 5.0 raises on longer input
# instead, so the cut is done here, explicitly, for both hashing and checking:
# existing hashes keep verifying and a bcrypt upgrade cannot turn a long
# password into a 500. PASSWORD_MAX_LENGTH is 20 characters, but 20 four-byte
# characters is 80 bytes, so the cut can matter.
_BCRYPT_MAX_BYTES = 72
_NUL = b"\x00"


def _secret_bytes(password: str) -> bytes:
    secret = password.encode("utf-8")
    if _NUL in secret:
        # The bcrypt C code stops at a NUL byte, so two passwords that differ
        # only after one would hash the same. passlib refused these; so does
        # this module.
        raise ValueError("bcrypt does not allow NUL bytes in a password")
    return secret[:_BCRYPT_MAX_BYTES]


def _hash(password: str) -> str:
    salt = bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)
    return bcrypt.hashpw(_secret_bytes(password), salt).decode("ascii")


def _verify(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_secret_bytes(password), hashed_password.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        # A NUL in the password (no stored hash can come from one) or a stored
        # value that is not a bcrypt hash. passlib raised on both, which became
        # a 500; neither can match, so it is a failed check.
        return False


# A real hash of a value nobody knows, verified against when a sign-in names an
# account that does not exist. Comparing against *something* is what keeps the
# response time the same either way; skipping the comparison would answer "does
# this email have an account" with a stopwatch, which is the question the
# status codes were changed to stop answering.
#
# Generated at import with the configured cost, so it takes exactly as long to
# verify as a real password does. One bcrypt round at startup.
DUMMY_PASSWORD_HASH = _hash(secrets.token_urlsafe(32))


async def get_password_hash(password: str) -> str:
    return await aio(_hash)(password)


async def verify_password(plain_password: str, hashed_password: str) -> bool:
    return await aio(_verify)(plain_password, hashed_password)
