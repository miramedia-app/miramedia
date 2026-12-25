"""Map OIDC group or role claims to the MiraMedia superuser flag."""

import logging
from typing import Any

from miramedia.auth.config import OpenIdConfig
from miramedia.auth.db import User
from miramedia.auth.exceptions import LastSuperuserError
from miramedia.auth.schemas import UserUpdate
from miramedia.auth.users import UserManager

log = logging.getLogger(__name__)


def group_names(value: object) -> set[str]:
    """Group names from a claim: a list of names, one name, or an object
    whose keys are the names (for example Zitadel project roles).
    """
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return {str(key) for key in value}
    if isinstance(value, list):
        return {str(item) for item in value if isinstance(item, str | int)}
    return set()


def is_admin_group_member(claims: dict[str, Any], oidc: OpenIdConfig) -> bool:
    """True only when the claim names one of the configured admin groups."""
    return bool(group_names(claims.get(oidc.groups_claim)) & set(oidc.admin_groups))


async def sync_superuser_from_groups(
    user_manager: UserManager,
    user: User,
    claims: dict[str, Any],
    oidc: OpenIdConfig,
) -> User:
    """Set ``is_superuser`` from the admin groups; return the stored user.

    Does nothing when no admin groups are configured. When the claim is
    missing, the role stays as it is: a provider that stops sending groups
    (for example after a scope change) must not demote every admin.
    """
    if not oidc.admin_groups:
        return user
    if oidc.groups_claim not in claims:
        log.warning(
            "OIDC login for user %s has no %r claim; superuser flag unchanged",
            user.id,
            oidc.groups_claim,
        )
        return user
    is_admin = is_admin_group_member(claims, oidc)
    if user.is_superuser == is_admin:
        return user
    log.info(
        "OIDC groups %s superuser for user %s",
        "grant" if is_admin else "remove",
        user.id,
    )
    try:
        return await user_manager.update(UserUpdate(is_superuser=is_admin), user)
    except LastSuperuserError:
        log.warning(
            "User %s keeps superuser: the OIDC groups would leave no administrator",
            user.id,
        )
        return user
