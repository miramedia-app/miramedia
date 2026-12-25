"""Server-side import-queue search: corpus parity, SQL shape, route contract."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import ARRAY, Text
from sqlalchemy.dialects import postgresql

from miramedia.imports.models import ImportQueueItem
from miramedia.imports.queue.search_text import search_fields, search_needle
from miramedia.imports.queue.sync import list_queue_page
from miramedia.imports.schemas import ImportTab
from miramedia.imports.service import _IMPORT_ITEM_ADAPTER, ImportsService

_REPO = Path(__file__).resolve().parents[1]
_CORPUS = json.loads(
    (_REPO / "tests" / "fixtures" / "import_queue_search_cases.json").read_text(
        encoding="utf-8"
    )
)
_MIGRATION_PATH = (
    _REPO / "alembic" / "versions" / "d0e1f2a3b4c5_import_queue_search_fields.py"
)


def _text(code_points: list[int]) -> str:
    return "".join(chr(cp) for cp in code_points)


def _code_points(text: str) -> list[int]:
    return [ord(ch) for ch in text]


# ---- compatibility corpus ----------------------------------------------------


@pytest.mark.parametrize("case", _CORPUS["folds"], ids=lambda c: c["name"])
def test_needle_folds_like_js_to_lower_case(case: dict) -> None:
    needle = search_needle(_text(case["input"]))
    assert needle is not None
    assert _code_points(needle) == case["output"]


@pytest.mark.parametrize("case", _CORPUS["queries"], ids=lambda c: c["name"])
def test_needle_trims_like_ecma_trim(case: dict) -> None:
    assert search_needle(case["raw"]) == case["needle"]


@pytest.mark.parametrize("case", _CORPUS["matches"], ids=lambda c: c["name"])
def test_search_fields_match_corpus(case: dict) -> None:
    item = _IMPORT_ITEM_ADAPTER.validate_python(case["item"])
    fields = search_fields(item)
    needle = search_needle(case["q"])
    assert len(fields) == 2
    # ``needle in field`` is the Python equivalent of ``strpos(field, needle) > 0``.
    matched = needle is None or any(needle in field for field in fields)
    assert matched is case["expected"]


def test_search_fields_are_not_trimmed() -> None:
    item = _IMPORT_ITEM_ADAPTER.validate_python(
        {
            "kind": "scan",
            "id": "/synthetic/x",
            "result": {
                "directory": " /Synthetic/X ",
                "detected_name": "\u00a0Name ",
                "library_name": "lib",
            },
        }
    )
    assert search_fields(item) == ["\u00a0name ", " /synthetic/x "]


# ---- one-statement list query ------------------------------------------------


class _RecordingSession:
    """AsyncSession stand-in: records statements and returns canned rows."""

    def __init__(
        self,
        rows: list[tuple[int, dict | None]],
        *,
        bootstrapped: bool = True,
    ) -> None:
        self.rows = rows
        self.bootstrapped = bootstrapped
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> Any:
        self.statements.append(stmt)
        result_rows = [
            SimpleNamespace(bootstrapped=self.bootstrapped, total=t, payload=p)
            for t, p in self.rows
        ]
        return SimpleNamespace(all=lambda: result_rows)


def _list(
    rows: list[tuple[int, dict | None]],
    *,
    q: str | None = None,
    include_integrity: bool = False,
    offset: int = 0,
    bootstrapped: bool = True,
) -> tuple[tuple[list[dict], int, bool], _RecordingSession]:
    db = _RecordingSession(rows, bootstrapped=bootstrapped)
    result = asyncio.run(
        list_queue_page(
            db,  # type: ignore[arg-type]
            tab=ImportTab.review,
            offset=offset,
            limit=50,
            include_integrity=include_integrity,
            q=q,
        )
    )
    return result, db


def _compiled(db: _RecordingSession) -> tuple[str, dict[str, Any]]:
    assert len(db.statements) == 1, "count and page must share one statement"
    compiled = db.statements[0].compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split()), dict(compiled.params)


def test_list_query_counts_and_pages_one_filtered_cte() -> None:
    _, db = _list([(0, None)], q="  Be%ta_\\'  ")
    sql, params = _compiled(db)
    # The table is read once, inside the CTE; totals and page derive from it.
    assert sql.count("FROM import_queue_item") == 1
    assert sql.startswith("WITH bootstrap AS")
    assert "matched AS" in sql
    assert "import_queue_bootstrap" in sql
    assert "SELECT count(*) AS total FROM matched" in sql
    assert "LEFT OUTER JOIN LATERAL" in sql
    assert "FROM unnest(import_queue_item.search_fields) AS search_field(value)" in sql
    # SQLAlchemy 2.1 renders explicit casts on PostgreSQL bound parameters.
    assert (
        "strpos(search_field.value, %(strpos_1)s::VARCHAR) > %(strpos_2)s::INTEGER"
        in sql
    )
    # The needle is bound (trimmed + folded), never spliced into SQL text.
    assert params["strpos_1"] == "be%ta_\\'"
    assert "be%ta" not in sql
    assert "lower(" not in sql.lower()
    assert "like" not in sql.lower()
    order = "bucket_rank ASC, {0}.sort_at DESC, {0}.kind ASC, {0}.ref_id ASC"
    assert f"ORDER BY matched.{order.format('matched')}" in sql
    assert sql.endswith(f"ORDER BY page.{order.format('page')}")


@pytest.mark.parametrize("q", [None, "", "   ", "\t\n", "\u00a0", "\ufeff"])
def test_blank_query_has_no_text_predicate(q: str | None) -> None:
    _, db = _list([(0, None)], q=q)
    sql, _ = _compiled(db)
    assert "unnest" not in sql
    assert "strpos" not in sql


def test_ordinary_user_excludes_integrity_from_count_and_page() -> None:
    _, db = _list([(0, None)], q="x")
    sql, params = _compiled(db)
    cte = sql.split(" SELECT totals.total", 1)[0]
    assert "import_queue_item.kind != %(kind_1)s" in cte
    assert params["kind_1"] == "integrity"


def test_superuser_includes_integrity() -> None:
    _, db = _list([(0, None)], q="x", include_integrity=True)
    sql, _ = _compiled(db)
    assert "kind !=" not in sql


def test_zero_matches_returns_empty_page_and_zero_total() -> None:
    (payloads, total, bootstrapped), _ = _list([(0, None)], q="nothing")
    assert (payloads, total, bootstrapped) == ([], 0, True)


def test_offset_past_end_keeps_filtered_total() -> None:
    (payloads, total, _), _ = _list([(7, None)], q="x", offset=500)
    assert (payloads, total) == ([], 7)


def test_page_rows_map_in_statement_order() -> None:
    first, second = {"id": "a"}, {"id": "b"}
    (payloads, total, _), _ = _list([(9, first), (9, second)])
    assert (payloads, total) == ([first, second], 9)


# ---- route contract ----------------------------------------------------------


@pytest.fixture
def imports_client(
    override_dependency: Callable[[Callable, object], None],
) -> Callable[..., tuple[TestClient, list[_RecordingSession]]]:
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.imports.dependencies import get_imports_service
    from miramedia.main import app

    def make(*, superuser: bool) -> tuple[TestClient, list[_RecordingSession]]:
        sessions: list[_RecordingSession] = []

        async def user() -> Any:
            return SimpleNamespace(
                id=uuid.uuid4(), is_superuser=superuser, is_active=True
            )

        def service() -> ImportsService:
            db = _RecordingSession([(0, None)])
            sessions.append(db)
            return ImportsService(
                repository=SimpleNamespace(db=db),  # type: ignore[arg-type]
                torrent_service=MagicMock(),
                show_service=MagicMock(),
                movie_service=MagicMock(),
            )

        async def superuser_only() -> Any:
            if not superuser:
                raise HTTPException(status_code=403)
            return await user()

        override_dependency(current_active_user, user)
        override_dependency(current_superuser, superuser_only)
        override_dependency(get_imports_service, service)
        return TestClient(app, raise_server_exceptions=False), sessions

    return make


@pytest.fixture(autouse=True)
def _bootstrapped_queue() -> Any:
    async def noop_rebuild(*_a: Any, **_k: Any) -> int:
        return 0

    with patch(
        "miramedia.imports.queue.sync.rebuild_import_queue",
        AsyncMock(side_effect=noop_rebuild),
    ):
        yield


@pytest.mark.parametrize(
    ("q", "status", "needle"),
    [
        (None, 200, None),
        ("   ", 200, None),
        ("a" * 200, 200, "a" * 200),
        ("a" * 201, 422, None),
        ("\U00010000" * 200, 200, "\U00010000" * 200),
        ("\U00010000" * 201, 422, None),
        # Overlong raw text is rejected before trimming, never truncated.
        (" " * 201, 422, None),
        (" " * 195 + "Beta" + " ", 200, "beta"),
    ],
    ids=[
        "absent",
        "blank",
        "200-ascii",
        "201-ascii",
        "200-non-bmp",
        "201-non-bmp",
        "201-whitespace",
        "200-padded",
    ],
)
def test_route_validates_raw_query_length(
    imports_client: Callable[..., tuple[TestClient, list[_RecordingSession]]],
    q: str | None,
    status: int,
    needle: str | None,
) -> None:
    client, sessions = imports_client(superuser=True)
    params = {"tab": "all"} if q is None else {"tab": "all", "q": q}
    response = client.get("/api/v1/imports", params=params)
    client.close()
    assert response.status_code == status, response.text
    if status != 200:
        assert all(not db.statements for db in sessions)
        return
    assert response.json() == {"items": [], "total": 0, "offset": 0, "limit": 50}
    (db,) = sessions
    assert len(db.statements) == 1, "warm list must use one SQL statement"
    sql, params_bound = _compiled(db)
    if needle is None:
        assert "strpos" not in sql
    else:
        assert params_bound["strpos_1"] == needle


def test_list_is_for_superusers_only(
    imports_client: Callable[..., tuple[TestClient, list[_RecordingSession]]],
) -> None:
    client, sessions = imports_client(superuser=False)
    response = client.get("/api/v1/imports")
    client.close()
    assert response.status_code == 403
    assert all(not db.statements for db in sessions)


# ---- migration ---------------------------------------------------------------


class _RecordingOp:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def execute(self, sql: Any) -> None:
        self.calls.append(("execute", str(sql)))

    def add_column(self, table: str, column: Any) -> None:
        self.calls.append(("add_column", table, column))

    def drop_column(self, table: str, name: str) -> None:
        self.calls.append(("drop_column", table, name))


def _migration_with(op: _RecordingOp) -> Any:
    spec = importlib.util.spec_from_file_location(
        "import_queue_search_fields", _MIGRATION_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = op
    return module


def test_migration_revision_chain() -> None:
    migration = _migration_with(_RecordingOp())
    assert migration.revision == "d0e1f2a3b4c5"
    assert migration.down_revision == "c9d0e1f2a3b4"


def test_migration_deletes_derived_rows_before_adding_required_column() -> None:
    op = _RecordingOp()
    _migration_with(op).upgrade()
    assert [c[0] for c in op.calls] == ["execute", "add_column"]
    assert op.calls[0][1].strip() == "DELETE FROM import_queue_item"
    _, table, column = op.calls[1]
    assert table == "import_queue_item"
    assert column.name == "search_fields"
    assert column.nullable is False
    assert column.server_default is None
    assert column.default is None
    assert isinstance(column.type, ARRAY)
    assert isinstance(column.type.item_type, Text)


def test_migration_downgrade_drops_only_the_new_column() -> None:
    op = _RecordingOp()
    _migration_with(op).downgrade()
    assert op.calls == [("drop_column", "import_queue_item", "search_fields")]


def test_model_column_matches_migration() -> None:
    column = ImportQueueItem.__table__.c.search_fields
    assert column.nullable is False
    assert column.server_default is None
    assert column.default is None
    assert isinstance(column.type, ARRAY)
    assert isinstance(column.type.item_type, Text)
