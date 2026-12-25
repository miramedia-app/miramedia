"""PostgreSQL: parallel first-visit setups give exactly one administrator."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.auth.db import User, UserDatabase
from miramedia.auth.exceptions import SetupCompleteError
from miramedia.auth.users import UserManager

pytestmark = pytest.mark.integration


def test_parallel_setup_gives_one_account(
    session_factory: async_sessionmaker[AsyncSession], run_async: Callable
) -> None:
    async def _setup(number: int) -> User:
        async with session_factory() as session:
            return await UserManager(UserDatabase(session)).create_first_admin(
                f"owner{number}@example.com", "first-visit-password"
            )

    async def _run() -> None:
        results = await asyncio.gather(
            *(_setup(number) for number in range(8)), return_exceptions=True
        )
        assert sum(isinstance(result, User) for result in results) == 1
        assert sum(isinstance(result, SetupCompleteError) for result in results) == 7
        async with session_factory() as session:
            emails = (await session.scalars(select(User.email))).all()
        assert len(emails) == 1

    run_async(_run())
