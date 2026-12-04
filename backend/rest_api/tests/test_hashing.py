"""Password hashing after the passlib → bcrypt switch.

The hashes below were made by passlib 1.7.4 + bcrypt 4.3.0 (the stack prod ran
until this change), cost 4. Every stored password hash in production came from
that code, so these must keep verifying, or every user is locked out.
"""

import asyncio

import bcrypt
import pytest
from src.utils import hashing

PASSLIB_HASHES = {
    "Correct-Horse9": "$2b$04$h/gGw0c8GkM3qeyWlmuYoeEydJYXH43u.WuTzHvhO5rvXsKKPWDmW",
    "pässwörd-ünï": "$2b$04$KsRVrmq8qqwTJeVdxl5Tyuu4LVCFkUrwhQbue94HSXM5X1NzN/9du",
    # 80 UTF-8 bytes: passlib cut it to 72 before hashing.
    "\U0001f512" * 20: "$2b$04$YylSz78pXYUYQbOhs0gJHe.3M22pnvyGIwekGV8RM4Z6sAftLgjdy",
    "\U0001f512" * 18: "$2b$04$ngE2Sam67B1e/QF0AXQJeOoTWexoxSzLhHJs41HPTIvMgSVnZA/U.",
}


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("password,stored", list(PASSLIB_HASHES.items()))
def test_passlib_hashes_still_verify(password: str, stored: str) -> None:
    assert run(hashing.verify_password(password, stored))
    assert not run(hashing.verify_password(password + "x", stored)) or len(
        password.encode()
    ) >= 72


def test_wrong_password_fails() -> None:
    stored = PASSLIB_HASHES["Correct-Horse9"]
    assert not run(hashing.verify_password("correct-Horse9", stored))
    assert not run(hashing.verify_password("", stored))


def test_long_secret_is_cut_to_72_bytes_like_passlib() -> None:
    # 18 locks = 72 bytes; 20 locks verifies against the 18-lock hash and back.
    assert run(hashing.verify_password("\U0001f512" * 20, PASSLIB_HASHES["\U0001f512" * 18]))
    assert run(hashing.verify_password("\U0001f512" * 18, PASSLIB_HASHES["\U0001f512" * 20]))


def test_new_hash_roundtrip_and_cost() -> None:
    stored = run(hashing.get_password_hash("New-Passw0rd!"))
    assert stored.startswith("$2b$")
    assert int(stored.split("$")[2]) == hashing.settings.BCRYPT_ROUNDS
    assert run(hashing.verify_password("New-Passw0rd!", stored))
    assert not run(hashing.verify_password("New-Passw0rd?", stored))


def test_long_password_hashes_without_error() -> None:
    # bcrypt >= 5 raises on > 72 bytes; the module must cut first.
    stored = run(hashing.get_password_hash("\U0001f512" * 20))
    assert bcrypt.checkpw(("\U0001f512" * 18).encode(), stored.encode())


def test_nul_byte_refused_on_hash_and_fails_on_verify() -> None:
    with pytest.raises(ValueError):
        run(hashing.get_password_hash("a\x00b"))
    assert not run(hashing.verify_password("a\x00b", PASSLIB_HASHES["Correct-Horse9"]))


@pytest.mark.parametrize("stored", ["not-a-hash", "", "$2b$04$short", "häsh"])
def test_malformed_stored_hash_is_a_failed_check(stored: str) -> None:
    assert not run(hashing.verify_password("Correct-Horse9", stored))


def test_dummy_hash_is_real_bcrypt_at_configured_cost() -> None:
    assert hashing.DUMMY_PASSWORD_HASH.startswith("$2b$")
    assert int(hashing.DUMMY_PASSWORD_HASH.split("$")[2]) == hashing.settings.BCRYPT_ROUNDS
    assert not run(hashing.verify_password("anything", hashing.DUMMY_PASSWORD_HASH))


def test_registration_rejects_nul_with_validation_error() -> None:
    # A 422 at the schema, not a ValueError (500) when the hash is made.
    import pydantic
    from src.auth.schemas import UserCreate

    fields = {name: None for name in UserCreate.model_fields}
    with pytest.raises(pydantic.ValidationError) as err:
        UserCreate.model_validate({**fields, "password": "Abc1!x\x00yz"})
    assert "NUL" in str(err.value)
