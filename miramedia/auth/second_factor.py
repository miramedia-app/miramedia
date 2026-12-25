"""A second login factor: time-based codes (RFC 6238) and recovery codes.

A user turns it on for the own account. The password login then also needs a
code from an authenticator app. The table stores the shared secret as it is,
because the server must calculate the same codes; the recovery codes are hashed.
"""

import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base
from miramedia.exceptions import ConflictError
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget

ISSUER = "MiraMedia"
STEP_SECONDS = 30
DIGITS = 6
# A clock can be one step too slow or too fast.
ALLOWED_DRIFT_STEPS = 1
RECOVERY_CODES = 8
CODE_MAX_LENGTH = 32

# Each check of a code or of the password for this feature counts, per user. The
# login limit for each address does not stop a guess from many addresses.
attempt_limiter = SlidingWindowLimiter(
    max_requests=effective_budget(10), window_seconds=600.0
)


class UserSecondFactor(Base):
    __tablename__ = "user_second_factor"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    secret: Mapped[str] = mapped_column(String(length=64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    # NULL until the user types the first correct code. The login ignores the row
    # until then.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The time step of the last accepted code: a code works one time only.
    last_step: Mapped[int | None] = mapped_column(BigInteger)
    recovery_codes: Mapped[list[str]] = mapped_column(JSON, default=list)


def totp(secret: str, step: int) -> str:
    """The code for one time step (HMAC-SHA1, six digits)."""
    digest = hmac.new(
        base64.b32decode(secret), step.to_bytes(8, "big"), hashlib.sha1
    ).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def matching_step(secret: str, code: str, now: float) -> int | None:
    """The time step near ``now`` that has this code, or ``None``."""
    current = int(now) // STEP_SECONDS
    found = None
    for step in range(current - ALLOWED_DRIFT_STEPS, current + ALLOWED_DRIFT_STEPS + 1):
        if hmac.compare_digest(totp(secret, step), code):
            found = step
    return found


def setup_uri(secret: str, email: str) -> str:
    """The address in the QR code that an authenticator app reads."""
    query = urlencode(
        {
            "secret": secret,
            "issuer": ISSUER,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{quote(f'{ISSUER}:{email}', safe='')}?{query}"


def _normalize(code: str) -> str:
    return re.sub(r"[^0-9a-z]", "", code.lower())


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _new_recovery_codes() -> tuple[list[str], list[str]]:
    """New codes for the user, and the hashes for the table."""
    raw = [
        base64.b32encode(secrets.token_bytes(10)).decode().lower()[:12]
        for _ in range(RECOVERY_CODES)
    ]
    shown = ["-".join((code[:4], code[4:8], code[8:])) for code in raw]
    return shown, [_hash(code) for code in raw]


async def get_factor(db: AsyncSession, user_id: uuid.UUID) -> UserSecondFactor | None:
    """The factor of the user when it is on, else ``None``."""
    return await db.scalar(
        select(UserSecondFactor).where(
            UserSecondFactor.user_id == user_id,
            UserSecondFactor.confirmed_at.is_not(None),
        )
    )


async def _locked_factor(
    db: AsyncSession, user_id: uuid.UUID
) -> UserSecondFactor | None:
    # The lock stops two logins in parallel with one code.
    return await db.scalar(
        select(UserSecondFactor)
        .where(UserSecondFactor.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def begin_setup(db: AsyncSession, user_id: uuid.UUID) -> str:
    """Store a new secret that is not active yet, and return it."""
    factor = await _locked_factor(db, user_id)
    if factor is not None and factor.confirmed_at is not None:
        msg = "Two-factor authentication is already on"
        raise ConflictError(msg)
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    if factor is None:
        db.add(UserSecondFactor(user_id=user_id, secret=secret))
    else:
        factor.secret = secret
        factor.created_at = datetime.now(UTC)
    await db.flush()
    return secret


async def confirm_setup(
    db: AsyncSession, user_id: uuid.UUID, code: str
) -> list[str] | None:
    """Turn the factor on. Return the recovery codes, or ``None`` for a wrong code."""
    factor = await _locked_factor(db, user_id)
    if factor is None or factor.confirmed_at is not None:
        msg = "Start the setup of two-factor authentication first"
        raise ConflictError(msg)
    step = matching_step(factor.secret, _normalize(code), time.time())
    if step is None:
        return None
    factor.confirmed_at = datetime.now(UTC)
    factor.last_step = step
    shown, factor.recovery_codes = _new_recovery_codes()
    await db.flush()
    return shown


async def use_code(db: AsyncSession, user_id: uuid.UUID, code: str) -> bool:
    """Check a code of the app or a recovery code, and use it up."""
    factor = await _locked_factor(db, user_id)
    if factor is None or factor.confirmed_at is None:
        return False
    code = _normalize(code)
    step = matching_step(factor.secret, code, time.time())
    if step is not None:
        if factor.last_step is not None and step <= factor.last_step:
            return False
        factor.last_step = step
        await db.flush()
        return True
    if (hashed := _hash(code)) in factor.recovery_codes:
        factor.recovery_codes = [c for c in factor.recovery_codes if c != hashed]
        await db.flush()
        return True
    return False


async def replace_recovery_codes(db: AsyncSession, user_id: uuid.UUID) -> list[str]:
    factor = await _locked_factor(db, user_id)
    if factor is None or factor.confirmed_at is None:
        msg = "Two-factor authentication is off"
        raise ConflictError(msg)
    shown, factor.recovery_codes = _new_recovery_codes()
    await db.flush()
    return shown


async def remove_factor(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(
        delete(UserSecondFactor).where(UserSecondFactor.user_id == user_id)
    )
