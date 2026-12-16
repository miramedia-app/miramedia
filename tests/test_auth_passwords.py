"""Password hasher edge cases beyond the golden-format contract."""

from __future__ import annotations

import bcrypt
from argon2 import PasswordHasher as Argon2PasswordHasher

from miramedia.auth.passwords import PasswordHasher


def test_unknown_hash_format_never_verifies() -> None:
    assert PasswordHasher().verify_and_update("secret", "plain-text") == (False, None)
    assert PasswordHasher().verify_and_update("secret", "") == (False, None)


def test_argon2_hash_with_old_parameters_is_upgraded() -> None:
    old = Argon2PasswordHasher(time_cost=2, memory_cost=19456).hash("secret-pass")

    verified, updated = PasswordHasher().verify_and_update("secret-pass", old)

    assert verified is True
    assert updated is not None
    assert updated.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


def test_legacy_bcrypt_hash_of_long_password_still_verifies() -> None:
    # Older bcrypt releases hashed only the first 72 bytes of a password.
    long_password = "p" * 80
    legacy = bcrypt.hashpw(long_password.encode()[:72], bcrypt.gensalt(rounds=4))

    verified, updated = PasswordHasher().verify_and_update(
        long_password, legacy.decode()
    )

    assert verified is True
    assert updated is not None
    assert updated.startswith("$argon2id$")


def test_corrupt_argon2_hash_does_not_verify() -> None:
    corrupt = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$bm90LWEtcmVhbC1kaWdlc3Q"
    assert PasswordHasher().verify_and_update("secret", corrupt) == (False, None)
