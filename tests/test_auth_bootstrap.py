"""The bootstrap admin's default password must be accepted by the password rule."""

import asyncio

from miramedia.auth.schemas import UserCreate
from miramedia.auth.users import DEFAULT_ADMIN_PASSWORD, UserManager
from tests.fakes.auth import MemoryUserDatabase


def test_default_admin_password_passes_the_password_rule() -> None:
    # Regression: the old default "admin" failed the 8-character rule, so
    # create_default_admin_user silently created no admin on fresh installs.
    manager = UserManager(MemoryUserDatabase())
    user = asyncio.run(
        manager.create(
            UserCreate(
                email="admin@example.com",
                password=DEFAULT_ADMIN_PASSWORD,
                is_superuser=True,
                is_verified=True,
            )
        )
    )
    assert user.is_superuser
    assert DEFAULT_ADMIN_PASSWORD == "miramedia"
