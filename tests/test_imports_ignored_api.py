"""Tests for listing and removing ignored import paths."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from miramedia.imports.models import IgnoredImportPath
from miramedia.imports.repository import ImportsRepository
from tests.fakes.auth import MemoryUserDatabase

PREFIX = "/api/v1/imports/ignored"


class _Result:
    def __init__(self, rows: list[IgnoredImportPath], rowcount: int = 0) -> None:
        self.rows = rows
        self.rowcount = rowcount

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[IgnoredImportPath]:
        return self.rows


class _IgnoredPathSession:
    """Small stateful session for the repository's single-table operations."""

    def __init__(self, rows: list[IgnoredImportPath]) -> None:
        self.rows = rows
        self.commits = 0

    async def execute(self, statement: Any) -> _Result:
        sql = str(statement)
        if sql.startswith("SELECT ignored_import_path"):
            assert "ORDER BY ignored_import_path.created_at DESC" in sql
            return _Result(
                sorted(self.rows, key=lambda row: row.created_at, reverse=True)
            )
        if sql.startswith("DELETE FROM ignored_import_path"):
            assert "ignored_import_path.id =" in sql
            ignored_id = next(iter(statement.compile().params.values()))
            before = len(self.rows)
            self.rows[:] = [row for row in self.rows if row.id != ignored_id]
            return _Result([], before - len(self.rows))
        raise AssertionError

    async def commit(self) -> None:
        self.commits += 1


def _row(path: str, created_at: datetime) -> IgnoredImportPath:
    return IgnoredImportPath(id=uuid.uuid4(), path=path, created_at=created_at)


@pytest.fixture
def ignored_client(
    override_dependency: Callable[[Callable, object], None],
) -> Callable[..., tuple[TestClient, Any, _IgnoredPathSession]]:
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.imports.dependencies import get_imports_repository
    from miramedia.main import app

    def make(*, rows: list[IgnoredImportPath] | None = None, user: str = "superuser"):
        session = _IgnoredPathSession(rows if rows is not None else [])
        repository = ImportsRepository(session)  # type: ignore[arg-type]

        async def _stub_session() -> Any:
            yield None

        def _repository() -> ImportsRepository:
            return repository

        override_dependency(get_session, _stub_session)
        if user == "superuser":

            async def _superuser() -> Any:
                return object()

            override_dependency(current_superuser, _superuser)
        elif user == "ordinary":
            from miramedia.auth.db import User
            from miramedia.auth.users import get_jwt_strategy, get_user_manager

            ordinary_user = User(
                id=uuid.uuid4(),
                email="ordinary@example.com",
                hashed_password="unused",
                is_active=True,
                is_verified=True,
                is_superuser=False,
            )

            class _UserManager:
                user_db = MemoryUserDatabase()

                def parse_id(self, raw_id: str) -> uuid.UUID:
                    return uuid.UUID(raw_id)

                async def get(self, _user_id: uuid.UUID) -> Any:
                    return ordinary_user

            async def _active_user() -> Any:
                return ordinary_user

            async def _user_manager() -> Any:
                yield _UserManager()

            strategy = get_jwt_strategy()
            token = asyncio.run(strategy.write_token(ordinary_user))
            override_dependency(current_active_user, _active_user)
            override_dependency(get_user_manager, _user_manager)
            override_dependency(get_jwt_strategy, lambda: strategy)
        client = TestClient(app, raise_server_exceptions=False)
        if user == "ordinary":
            client.headers["Authorization"] = f"Bearer {token}"
        override_dependency(get_imports_repository, _repository)
        return client, repository, session

    return make


def test_list_ignored_paths_returns_newest_first_and_serializes(ignored_client) -> None:
    older = _row("/media/older", datetime(2026, 1, 1, tzinfo=UTC))
    newer = _row("/media/newer", datetime(2026, 2, 1, tzinfo=UTC))
    client, _repository, _session = ignored_client(rows=[older, newer])

    response = client.get(PREFIX)

    assert response.status_code == 200
    assert response.json() == [
        {"id": str(newer.id), "path": newer.path, "created_at": "2026-02-01T00:00:00Z"},
        {"id": str(older.id), "path": older.path, "created_at": "2026-01-01T00:00:00Z"},
    ]


def test_delete_removes_only_matching_row_and_is_idempotent(ignored_client) -> None:
    target = _row("/media/target", datetime(2026, 1, 1, tzinfo=UTC))
    unrelated = _row("/media/unrelated", datetime(2026, 2, 1, tzinfo=UTC))
    client, _repository, session = ignored_client(rows=[target, unrelated])

    response = client.delete(f"{PREFIX}/{target.id}")

    assert response.status_code == 204
    assert [row.id for row in session.rows] == [unrelated.id]
    assert session.commits == 1
    assert client.delete(f"{PREFIX}/{target.id}").status_code == 204
    assert [row.id for row in session.rows] == [unrelated.id]
    assert session.commits == 2


def test_delete_rejects_invalid_uuid(ignored_client) -> None:
    client, _repository, _session = ignored_client()
    assert client.delete(f"{PREFIX}/not-a-uuid").status_code == 422


@pytest.mark.parametrize("method", ["get", "delete"])
def test_anonymous_requests_require_superuser(ignored_client, method) -> None:
    row = _row("/media/ignored", datetime(2026, 1, 1, tzinfo=UTC))
    client, _repository, session = ignored_client(user="anonymous", rows=[row])
    response = getattr(client, method)(
        PREFIX if method == "get" else f"{PREFIX}/{row.id}"
    )
    assert response.status_code == 401
    assert session.rows == [row]


@pytest.mark.parametrize("method", ["get", "delete"])
def test_authenticated_ordinary_user_is_denied_by_current_superuser(
    ignored_client, method
) -> None:
    row = _row("/media/ignored", datetime(2026, 1, 1, tzinfo=UTC))
    client, _repository, session = ignored_client(user="ordinary", rows=[row])
    response = getattr(client, method)(
        PREFIX if method == "get" else f"{PREFIX}/{row.id}"
    )
    assert response.status_code == 403, response.text
    assert session.rows == [row]
