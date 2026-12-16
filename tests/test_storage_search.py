"""DB-free storage diagnostics search: trim, route contract, SQL shape."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from miramedia.storage.repository import (
    StorageHealthRepository,
    normalize_storage_query,
)
from tests.test_storage_health_repository import _RecordingSession

_REPO = Path(__file__).resolve().parents[1]
_CORPUS = json.loads(
    (_REPO / "tests/fixtures/storage_search_cases.json").read_text(encoding="utf-8")
)


def _run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    ("raw", "needle"),
    [
        ("  alpha  ", "alpha"),
        ("\ufeffalpha", "alpha"),
        ("\u0085alpha", "\u0085alpha"),
        ("\u001calpha", "\u001calpha"),
        (" \u00a0 ", None),
        ("\u1680alpha\u3000", "alpha"),
        ("\u2028alpha\u2029", "alpha"),
        (None, None),
    ],
    ids=[
        "spaces",
        "feff",
        "nel-kept",
        "fs-kept",
        "nbsp-only",
        "ogham-ideographic",
        "line-paragraph-sep",
        "none",
    ],
)
def test_normalize_storage_query_ecma_trim(raw: str | None, needle: str | None) -> None:
    assert normalize_storage_query(raw) == needle


def _compiled_paginate(*, q: str | None) -> tuple[str, dict[str, Any]]:
    session = _RecordingSession(rows=[(0, None, None, None)])
    repo = StorageHealthRepository(session)  # type: ignore[arg-type]
    _run(repo.paginate_keys(offset=0, limit=50, q=q))
    assert len(session.executes) == 1
    compiled = session.executes[0].compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split()), dict(compiled.params)


def test_paginate_one_statement_with_count_and_page_ctes() -> None:
    sql, _ = _compiled_paginate(q="alpha")
    assert "health_total" in sql or "health_keys" in sql
    assert "health_page" in sql or "offset" in sql
    assert "union" in sql.lower()


@pytest.mark.parametrize("q", [None, "", "   ", "\t\n", "\u00a0", "\ufeff"])
def test_blank_query_omits_text_predicate(q: str | None) -> None:
    sql, params = _compiled_paginate(q=q)
    assert "und-x-icu" not in sql
    assert "strpos" not in sql
    assert "storage_q" not in params


def test_search_binds_trimmed_needle_not_literal_in_sql() -> None:
    sql, params = _compiled_paginate(q="  Be%ta_\\  ")
    assert "be%ta" not in sql.lower().replace("storage_q", "")
    assert params["storage_q"] == "Be%ta_\\"
    assert "ilike" not in sql
    assert "und-x-icu" in sql
    assert "strpos" in sql


@pytest.fixture
def storage_list_client(
    override_dependency: Callable[[Callable, object], None],
) -> Callable[..., tuple[TestClient, list[dict[str, Any]]]]:
    from miramedia.auth.users import current_superuser
    from miramedia.main import app
    from miramedia.storage.dependencies import get_storage_health_service

    calls: list[dict[str, Any]] = []

    def make(*, superuser: bool = True) -> tuple[TestClient, list[dict[str, Any]]]:
        calls.clear()

        async def _superuser() -> Any:
            if not superuser:
                from fastapi import HTTPException

                raise HTTPException(status_code=403, detail="Forbidden")
            user = MagicMock()
            user.is_superuser = True
            return user

        class _StubService:
            async def list_files(self, **kwargs: Any) -> Any:
                calls.append(dict(kwargs))
                from miramedia.storage.schemas import PaginatedStorageHealthFiles

                return PaginatedStorageHealthFiles(
                    items=[],
                    total=0,
                    offset=kwargs["offset"],
                    limit=kwargs["limit"],
                    next_offset=None,
                )

        stub = _StubService()

        override_dependency(current_superuser, _superuser)
        override_dependency(get_storage_health_service, lambda: stub)
        return TestClient(app, raise_server_exceptions=False), calls

    return make


@pytest.mark.parametrize(
    ("q", "status"),
    [
        (None, 200),
        ("   ", 200),
        ("a" * 200, 200),
        ("a" * 201, 422),
        ("\U00010000" * 200, 200),
        ("\U00010000" * 201, 422),
        (" " * 201, 422),
        ("al\x00pha", 422),
    ],
    ids=[
        "absent",
        "blank",
        "200-ascii",
        "201-ascii",
        "200-non-bmp",
        "201-non-bmp",
        "201-whitespace",
        "nul",
    ],
)
def test_route_validates_raw_query(
    storage_list_client: Callable[..., tuple[TestClient, list[dict[str, Any]]]],
    q: str | None,
    status: int,
) -> None:
    client, calls = storage_list_client()
    params: dict[str, Any] = {"offset": 0, "limit": 50}
    if q is not None:
        params["q"] = q
    response = client.get("/api/v1/diagnostics/storage/files", params=params)
    client.close()
    assert response.status_code == status, response.text
    if status != 200:
        assert calls == []
        return
    assert len(calls) == 1
