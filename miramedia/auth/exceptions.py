"""Errors raised by the user manager; routers map them to HTTP responses."""

from typing import Any


class AuthError(Exception):
    """Base class for user-manager errors."""


class InvalidUserIdError(AuthError):
    """A user id is not a valid UUID."""


class UserAlreadyExistsError(AuthError):
    """Another user already has this email address or provider account."""


class UserNotFoundError(AuthError):
    """No user matches the id, email address or provider account."""


class UserInactiveError(AuthError):
    """The user is deactivated."""


class UserAlreadyVerifiedError(AuthError):
    """The user's email address is already verified."""


class InvalidVerifyTokenError(AuthError):
    """The email-verification token is bad, expired or for another address."""


class InvalidResetPasswordTokenError(AuthError):
    """The password-reset token is bad, expired or already used."""


class SetupRequiredError(AuthError):
    """No user exists: only an administrator may take the first account."""


class SetupCompleteError(AuthError):
    """A user exists, so the first-visit setup is over."""


class LastSuperuserError(AuthError):
    """The change would leave no active administrator."""


class InvalidCurrentPasswordError(AuthError):
    """The user did not prove the current password."""


class InvalidPasswordError(AuthError):
    """The new password fails the password policy."""

    def __init__(self, reason: Any) -> None:  # noqa: ANN401 -- message or structured reason
        super().__init__(reason)
        self.reason = reason
