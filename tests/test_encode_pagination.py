"""DB-free SQL tests for one-page encode status groups."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.encode.service import EncodeService


class _Rows:
    def all(self) -> list[object]:
        return []


class _Session:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def scalar(self, stmt: Any) -> int:
        self.statements.append(stmt)
        return 0

    async def scalars(self, stmt: Any) -> _Rows:
        self.statements.append(stmt)
        return _Rows()


def _sql(stmt: Any) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _list(session: _Session, **kwargs: Any) -> None:
    asyncio.run(EncodeService(session).list_jobs(**kwargs))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("statuses", "predicate"),
    [
        (("pending", "running"), "encode_job.status IN ('pending', 'running')"),
        (
            ("completed", "failed", "cancelled"),
            "encode_job.status IN ('completed', 'failed', 'cancelled')",
        ),
    ],
)
def test_group_page_uses_one_status_set_and_stable_order(
    statuses: tuple[str, ...], predicate: str
) -> None:
    session = _Session()
    _list(session, status=None, offset=4950, limit=50, statuses=statuses)

    count_stmt, row_stmt = session.statements
    count_sql = _sql(count_stmt)
    row_sql = _sql(row_stmt)

    assert count_sql.count(predicate) == 1
    assert row_sql.count(predicate) == 1
    assert row_stmt.whereclause.compare(count_stmt.whereclause)
    assert "ORDER BY encode_job.created_at DESC, encode_job.id DESC" in row_sql
    assert "ORDER BY" not in count_sql
    assert row_sql.count("LIMIT 50") == 1
    assert row_sql.count("OFFSET 4950") == 1
    assert "LIMIT" not in count_sql
    assert "OFFSET" not in count_sql


def test_single_status_page_keeps_equality_and_id_tie_break() -> None:
    session = _Session()
    _list(session, status="pending", offset=0, limit=50, statuses=None)

    count_stmt, row_stmt = session.statements
    count_sql = _sql(count_stmt)
    row_sql = _sql(row_stmt)

    assert "encode_job.status = 'pending'" in count_sql
    assert "encode_job.status = 'pending'" in row_sql
    assert " IN " not in count_sql
    assert " IN " not in row_sql
    assert row_stmt.whereclause.compare(count_stmt.whereclause)
    assert "ORDER BY encode_job.created_at DESC, encode_job.id DESC" in row_sql
    assert "LIMIT 50 OFFSET 0" in row_sql
    assert "LIMIT" not in count_sql
    assert "OFFSET" not in count_sql


def test_unfiltered_page_has_no_status_predicate() -> None:
    session = _Session()
    _list(session, status=None, offset=0, limit=50)

    count_stmt, row_stmt = session.statements
    assert count_stmt.whereclause is None
    assert row_stmt.whereclause is None
    assert "ORDER BY encode_job.created_at DESC, encode_job.id DESC" in _sql(row_stmt)
