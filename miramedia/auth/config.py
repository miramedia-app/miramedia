# ruff: noqa: RUF012 -- pydantic copies mutable defaults; ruff cannot see the base class.
import functools
import logging
import os
import secrets

from pydantic import Field, field_validator

from miramedia.settings_base import SettingsSection

log = logging.getLogger(__name__)

PLACEHOLDER_TOKEN_SECRET = "CHANGE_ME_GENERATE_RANDOM_STRING"  # noqa: S105 -- known placeholder, not a secret
MAX_SESSION_LIFETIME_SECONDS = 60 * 60 * 24 * 366


def validate_session_lifetime_value(value: int) -> int:
    if value <= 0 or value > MAX_SESSION_LIFETIME_SECONDS:
        msg = (
            "session_lifetime must be between 1 and "
            f"{MAX_SESSION_LIFETIME_SECONDS} seconds"
        )
        raise ValueError(msg)
    return value


@functools.cache  # The settings are read many times; one secret and one warning are enough.
def _ephemeral_token_secret() -> str:
    log.warning(
        "auth.token_secret is not configured — using an ephemeral random "
        "secret for this process. Sessions will not survive restarts and "
        "multiple replicas will not share sessions. Generate a persistent "
        "one with: openssl rand -hex 32 — then set [auth] token_secret in "
        "config.toml."
    )
    return secrets.token_hex()


def _clean_names(values: list[str]) -> list[str]:
    """Strip each entry and drop empty ones, keeping the order."""
    return [v.strip() for v in values if v and v.strip()]


class OpenIdConfig(SettingsSection):
    client_id: str = ""
    client_secret: str = ""
    configuration_endpoint: str = ""
    enabled: bool = False
    name: str = "OAuth2"
    # Scopes requested in addition to "openid email profile", for example
    # "groups" or a provider-specific role scope.
    extra_scopes: list[str] = []
    # Claim in the ID token or userinfo that lists the user's groups or roles.
    groups_claim: str = "groups"
    # Members of any of these groups become superusers when they log in with
    # OIDC; other OIDC users lose superuser. Empty: OIDC login never changes roles.
    admin_groups: list[str] = []
    # Refuse password login and registration while OIDC is active.
    disable_password_login: bool = False

    @field_validator("extra_scopes")
    @classmethod
    def validate_extra_scopes(cls, value: list[str]) -> list[str]:
        scopes = _clean_names(value)
        if any(" " in scope for scope in scopes):
            msg = "extra_scopes entries must not contain spaces"
            raise ValueError(msg)
        return scopes

    @field_validator("admin_groups")
    @classmethod
    def validate_admin_groups(cls, value: list[str]) -> list[str]:
        return _clean_names(value)

    @field_validator("groups_claim")
    @classmethod
    def validate_groups_claim(cls, value: str) -> str:
        return value.strip() or "groups"


class AuthConfig(SettingsSection):
    # to get a signing key run:
    # openssl rand -hex 32
    token_secret: str = Field(default_factory=_ephemeral_token_secret)
    session_lifetime: int = 60 * 60 * 24
    admin_emails: list[str] = []
    email_password_resets: bool = False
    allow_registration: bool = False
    openid_connect: OpenIdConfig = OpenIdConfig()
    # None = auto: Secure iff misc.frontend_url is https. Set explicitly only
    # for setups where the scheme of frontend_url doesn't match what the
    # browser sees (e.g. TLS-terminating proxy in front of an http URL).
    cookie_secure: bool | None = None

    @field_validator("session_lifetime")
    @classmethod
    def validate_session_lifetime(cls, value: int) -> int:
        return validate_session_lifetime_value(value)

    @field_validator("token_secret")
    @classmethod
    def validate_token_secret(cls, value: str) -> str:
        if value == PLACEHOLDER_TOKEN_SECRET or len(value) < 32:
            if os.environ.get("MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET") == "1":
                log.warning(
                    "auth.token_secret is the placeholder or too short; "
                    "MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET=1 is set — using an "
                    "ephemeral random secret for this process (sessions will not "
                    "survive restarts)."
                )
                return secrets.token_hex()
            msg = (
                "auth.token_secret must be a random string of at least 32 "
                "characters and must not be the placeholder value. Generate one "
                "with: openssl rand -hex 32 — then set [auth] token_secret in "
                "config.toml."
            )
            raise ValueError(msg)
        return value
