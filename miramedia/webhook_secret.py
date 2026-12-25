"""The check of a message from a program that has no account."""

import hmac

from fastapi import Request

from miramedia.exceptions import NotFoundError, UnauthorizedError
from miramedia.rate_limit import SlidingWindowLimiter


def require_webhook_secret(
    request: Request, limiter: SlidingWindowLimiter, *, sent: str, expected: str
) -> None:
    """Refuse a message without the secret. An empty ``expected`` turns it off."""
    limiter.check(request.client.host if request.client else "unknown")
    if not expected:
        msg = "This webhook is off."
        raise NotFoundError(msg)
    if not hmac.compare_digest(sent.encode(), expected.encode()):
        msg = "The secret is wrong."
        raise UnauthorizedError(msg)
