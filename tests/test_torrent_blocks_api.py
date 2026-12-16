"""Route tests for superuser deny-list operations."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

PREFIX = "/api/v1/torrents/blocks"


@pytest.fixture
def block_client(override_dependency: Callable[[Callable, object], None]):
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.torrents.dependencies import get_torrent_repository

    class Repository:
        def __init__(self):
            self.rows = [
                {
                    "info_hash": "ab" * 20,
                    "title": "Newest",
                    "reason": "user_blocked",
                    "blocked_at": datetime.now(UTC),
                },
                {
                    "info_hash": "cd" * 20,
                    "title": None,
                    "reason": "no_meaningful_video",
                    "blocked_at": datetime.now(UTC) - timedelta(days=1),
                },
            ]

        async def list_blocked_hashes(self):
            return self.rows

        async def remove_blocked_hash(self, info_hash: str) -> bool:
            remaining = [row for row in self.rows if row["info_hash"] != info_hash]
            removed = len(remaining) != len(self.rows)
            self.rows = remaining
            return removed

    repo = Repository()

    async def stub_session():
        yield None

    async def active_user():
        return object()

    async def superuser():
        return object()

    override_dependency(get_session, stub_session)
    override_dependency(current_active_user, active_user)
    override_dependency(get_torrent_repository, lambda: repo)
    override_dependency(current_superuser, superuser)
    return TestClient(app, raise_server_exceptions=False), repo


def test_list_blocks_returns_newest_first_with_all_fields(block_client) -> None:
    client, _repo = block_client
    response = client.get(PREFIX)
    assert response.status_code == 200
    rows = response.json()
    assert [row["title"] for row in rows] == ["Newest", None]
    assert set(rows[0]) == {"info_hash", "title", "reason", "blocked_at"}


def test_delete_block_removes_row_and_accepts_40_char_hash(block_client) -> None:
    client, _repo = block_client
    info_hash = "ab" * 20
    response = client.delete(f"{PREFIX}/{info_hash}")
    assert response.status_code == 204
    rows = client.get(PREFIX).json()
    assert info_hash not in {row["info_hash"] for row in rows}


def test_delete_accepts_64_char_hash(block_client) -> None:
    client, _repo = block_client
    assert client.delete(f"{PREFIX}/{'12' * 32}").status_code == 204


def test_delete_unknown_hash_returns_204_and_keeps_rows(block_client) -> None:
    client, _repo = block_client
    before = client.get(PREFIX).json()
    response = client.delete(f"{PREFIX}/{'ef' * 20}")
    assert response.status_code == 204
    assert client.get(PREFIX).json() == before


def test_delete_rejects_invalid_hash(block_client) -> None:
    client, _repo = block_client
    assert client.delete(f"{PREFIX}/not-a-hash").status_code == 422


def test_authenticated_non_superuser_gets_403_for_list_and_delete(
    block_client,
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_active_user, current_superuser

    class User:
        is_superuser = False

    async def authenticated_user() -> Any:
        return User()

    async def reject_non_superuser() -> Any:
        raise HTTPException(status_code=403, detail="Forbidden")

    client, _repo = block_client
    override_dependency(current_active_user, authenticated_user)
    override_dependency(current_superuser, reject_non_superuser)
    assert client.get(PREFIX).status_code == 403
    assert client.delete(f"{PREFIX}/{'ab' * 20}").status_code == 403


def test_unauthorized_delete_returns_401(
    block_client,
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_superuser

    async def anonymous() -> Any:
        raise HTTPException(status_code=401, detail="Unauthorized")

    client, _repo = block_client
    override_dependency(current_superuser, anonymous)
    assert client.delete(f"{PREFIX}/{'ab' * 20}").status_code == 401


def test_anonymous_list_requires_superuser(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_active_user
    from miramedia.main import app

    async def anonymous() -> Any:
        raise HTTPException(status_code=401, detail="Unauthorized")

    override_dependency(current_active_user, anonymous)
    assert TestClient(app, raise_server_exceptions=False).get(PREFIX).status_code == 401


def test_blocks_literal_route_is_not_parsed_as_torrent_id(block_client) -> None:
    client, _repo = block_client
    assert client.get(PREFIX).status_code != 422
