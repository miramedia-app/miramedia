"""Password hashing: argon2id for new hashes, bcrypt verification for old ones.

The formats match what pwdlib (used by fastapi-users) wrote, so stored hashes
stay valid: argon2id with the argon2-cffi defaults (m=65536, t=3, p=4), and
legacy ``$2b$`` bcrypt hashes, which are replaced with argon2id on login.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import weakref
from collections.abc import Callable

import bcrypt
from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher as Argon2PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from miramedia.owned_tasks import wait_owned

_ARGON2_HASH = re.compile(
    r"\$argon2(?:id|i|d)\$(?:v=\d+\$)?m=\d+,t=\d+,p=\d+\$[^$]+\$[^$]+"
)
_BCRYPT_HASH = re.compile(r"\$2[abxy]\$\d{2}\$[A-Za-z0-9+/.]{53}")
# bcrypt reads only the first 72 bytes of a password. Older bcrypt releases cut
# longer passwords silently; bcrypt 5 raises instead, so cut them the same way.
_BCRYPT_MAX_PASSWORD_BYTES = 72


class PasswordHasher:
    """Hash and verify passwords; report when a stored hash must be replaced."""

    def __init__(self) -> None:
        self._argon2 = Argon2PasswordHasher()

    def hash(self, password: str) -> str:
        return self._argon2.hash(password)

    def verify_and_update(
        self, plain_password: str, hashed_password: str
    ) -> tuple[bool, str | None]:
        """Return ``(verified, new_hash)``; ``new_hash`` is set when the stored
        hash uses an old format or old argon2 parameters. An unknown hash
        format never verifies.
        """
        if _ARGON2_HASH.fullmatch(hashed_password):
            try:
                self._argon2.verify(hashed_password, plain_password)
            except (VerificationError, InvalidHashError):
                return False, None
            if self._argon2.check_needs_rehash(hashed_password):
                return True, self.hash(plain_password)
            return True, None
        if _BCRYPT_HASH.fullmatch(hashed_password):
            password_bytes = plain_password.encode()[:_BCRYPT_MAX_PASSWORD_BYTES]
            if not bcrypt.checkpw(password_bytes, hashed_password.encode()):
                return False, None
            return True, self.hash(plain_password)
        return False, None

    def generate(self) -> str:
        """Return a random password for accounts that log in with OIDC only."""
        return secrets.token_urlsafe()


password_hasher = PasswordHasher()

_PASSWORD_WORK_LIMITERS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, CapacityLimiter
] = weakref.WeakKeyDictionary()


def _password_work_limiter() -> CapacityLimiter:
    loop = asyncio.get_running_loop()
    limiter = _PASSWORD_WORK_LIMITERS.get(loop)
    if limiter is None:
        limiter = CapacityLimiter(2)
        _PASSWORD_WORK_LIMITERS[loop] = limiter
    return limiter


async def _run_password_work[*Ts, T](fn: Callable[[*Ts], T], *args: *Ts) -> T:
    limiter = _password_work_limiter()
    # A private task keeps the limiter slot held until the thread returns: a
    # direct Task.cancel() of the caller would otherwise release it early.
    task = asyncio.create_task(to_thread.run_sync(fn, *args, limiter=limiter))
    return await wait_owned(task)


async def hash_password(hasher: PasswordHasher, password: str) -> str:
    """Hash ``password`` in a worker thread with bounded concurrency."""
    return await _run_password_work(hasher.hash, password)


async def verify_and_update_password(
    hasher: PasswordHasher,
    plain_password: str,
    hashed_password: str,
) -> tuple[bool, str | None]:
    """Verify a password in a worker thread with bounded concurrency."""
    return await _run_password_work(
        hasher.verify_and_update, plain_password, hashed_password
    )
