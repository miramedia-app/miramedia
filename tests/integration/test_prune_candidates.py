"""The query of the prune candidates against PostgreSQL."""

from __future__ import annotations

import uuid

import pytest

from miramedia.auth.db import OAuthAccount, User
from miramedia.prune.repository import PruneRepository
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration


def _user(name: str, *, active: bool = True) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"{name}@example.com",
        hashed_password="x",
        is_active=active,
        is_verified=True,
    )


def test_candidates_have_the_watched_state_of_each_active_user(db, run_async) -> None:
    async def _run() -> None:
        linked = _user("linked")
        linked.oauth_accounts = [
            OAuthAccount(
                oauth_name=name,
                account_id=name,
                account_email=linked.email,
            )
            for name in ("one", "two")
        ]
        db.add_all([linked, _user("plain"), _user("off", active=False)])
        movie, _ = await insert_movie_file(db)
        await insert_movie_file(db)
        await insert_show_episode_file(db)
        await db.commit()

        candidates = await PruneRepository(db).load_candidates(
            include_movies=True, include_episodes=True
        )

        assert {candidate.kind for candidate in candidates} == {"movie", "episode"}
        assert movie.id in {candidate.media_id for candidate in candidates}
        assert [len(candidate.watches) for candidate in candidates] == [2, 2, 2]

    run_async(_run())
