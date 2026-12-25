"""Scan publish must keep live manual-import claims.

The scanner used to delete every cache row and insert its older results.
These tests pause a scan after the snapshot, change a row, then let the
scan publish. The assertions check the cache bytes and whether the original
worker can still finish.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Delete, Insert
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import Select

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401 - mappers of the related tables
from miramedia.imports.repository import (
    BEGIN_MANUAL_SCAN_WORKER_SQL,
    CLAIM_SCAN_CACHE_ROW_SQL,
    COMPLETE_MANUAL_SCAN_IMPORT_SQL,
    FAIL_MANUAL_SCAN_IMPORT_SQL,
    RESET_IMPORT_BATCH_IF_IDLE_SQL,
    ImportsRepository,
    ScanClaimResult,
    ScanWorkerBeginResult,
)
from miramedia.imports.schemas import MediaType, ScanCandidate, ScanResult
from miramedia.imports.tasks import _scan_and_cache

_SHOW = "/libraries/Show"
_OBSOLETE = "/libraries/Obsolete"
_FRESH = "/libraries/Fresh"
_IGNORED = "/libraries/Ignored"
_HELD = "/libraries/Held"
_STILL = "/libraries/Still"


class _Row:
    def __init__(self, directory: str, payload: dict[str, Any]) -> None:
        self.directory = directory
        self.payload = payload


class _Result:
    def __init__(self, rows: list[object], *, rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def first(self) -> object | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[object]:
        return list(self._rows)

    def scalars(self) -> _Result:
        return self


def _sql_text(stmt: object) -> str:
    if isinstance(stmt, TextClause):
        return stmt.text
    return str(stmt)


def _batch_rows(
    params: dict[str, Any], prefix: str, fields: tuple[str, ...]
) -> list[dict[str, Any]]:
    indexes = {
        int(key.rsplit("_", 1)[-1])
        for key in params
        if key.startswith(f"{prefix}_{fields[0]}_")
    }
    return [
        {field: params[f"{prefix}_{field}_{index}"] for field in fields}
        for index in sorted(indexes)
    ]


class _ScanState:
    """In-memory scan cache. Conditional SQL is honored only when present."""

    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = {directory: dict(payload) for directory, payload in rows.items()}
        self.ignored: set[str] = set()
        self.events: list[str] = []
        self.statements: list[str] = []
        self.full_wipes = 0
        self.conditional_updates: list[dict[str, Any]] = []
        self.conditional_deletes: list[dict[str, Any]] = []
        self.scan_run = SimpleRun()

    async def commit(self) -> None:
        self.events.append("commit")

    async def rollback(self) -> None:
        self.events.append("rollback")

    def add(self, obj: object) -> None:
        path = getattr(obj, "path", None)
        if isinstance(path, str):
            self.ignored.add(path)

    async def get(self, model: object, _ident: object) -> SimpleRun | None:
        if getattr(model, "__name__", "") == "ScanRun":
            return self.scan_run
        return None

    async def get_one(self, model: object, ident: object, **_kw: object) -> SimpleRun:
        row = await self.get(model, ident)
        assert row is not None
        return row

    async def scalar(self, stmt: Select) -> str | None:
        directory = stmt.compile().params["directory_1"]
        return directory if directory in self.rows else None

    async def execute(
        self, stmt: object, params: dict[str, Any] | list[dict[str, Any]] | None = None
    ) -> _Result:
        self.statements.append(_sql_text(stmt).strip())
        if isinstance(stmt, TextClause):
            return self._execute_text(
                stmt.text.strip(), params if isinstance(params, dict) else {}
            )
        if isinstance(stmt, Delete):
            return self._execute_delete(stmt)
        if isinstance(stmt, Insert) and stmt.table.name == "scan_run":
            return _Result([])
        if isinstance(stmt, Insert):
            return self._execute_insert(stmt, params)
        if isinstance(stmt, Select):
            return self._execute_select(stmt)
        msg = f"unexpected statement: {type(stmt).__name__} {stmt}"
        raise AssertionError(msg)

    def _execute_text(self, sql: str, params: dict[str, Any]) -> _Result:
        if sql == CLAIM_SCAN_CACHE_ROW_SQL.strip():
            return self._claim(params)
        if sql == BEGIN_MANUAL_SCAN_WORKER_SQL.strip():
            return self._begin(params)
        if sql == COMPLETE_MANUAL_SCAN_IMPORT_SQL.strip():
            return self._complete(params)
        if sql == FAIL_MANUAL_SCAN_IMPORT_SQL.strip():
            return self._fail(params)
        if sql == RESET_IMPORT_BATCH_IF_IDLE_SQL.strip():
            return _Result([])
        if sql.startswith("SELECT directory") and "FOR UPDATE" in sql:
            return _Result([(directory,) for directory in sorted(self.rows)])
        if sql.startswith("UPDATE scan_result_cache") and "expected_payload" in sql:
            return self._conditional_update(sql, params)
        if (
            sql.startswith("DELETE FROM scan_result_cache")
            and "expected_payload" in sql
        ):
            return self._conditional_delete(sql, params)
        if sql.startswith("INSERT INTO scan_result_cache") and "v.directory" in sql:
            return self._conditional_insert(sql, params)
        if "import_batch" in sql:
            return _Result([])
        msg = f"unexpected SQL: {sql[:160]}"
        raise AssertionError(msg)

    def _claim(self, params: dict[str, Any]) -> _Result:
        payload = self.rows.get(params["directory"])
        if payload is None:
            return _Result([])
        if payload.get("status") not in {"pending", "failed"}:
            return _Result([])
        if payload.get("media_type_hint") != params["media_type"]:
            return _Result([])
        payload.pop("import_error", None)
        payload.pop("claim_token", None)
        payload.pop("worker_started_at", None)
        payload["status"] = "queued"
        payload["queued_at"] = params["queued_at"]
        payload["claim_token"] = params["claim_token"]
        return _Result([(params["directory"],)])

    def _begin(self, params: dict[str, Any]) -> _Result:
        payload = self.rows.get(params["directory"])
        if payload is None:
            return _Result([])
        if (
            payload.get("status") == "queued"
            and payload.get("media_type_hint") == params["media_type"]
            and payload.get("claim_token") == params["claim_token"]
            and payload.get("worker_started_at") is None
        ):
            payload["worker_started_at"] = params["worker_started_at"]
            return _Result([(params["directory"],)])
        return _Result([])

    def _complete(self, params: dict[str, Any]) -> _Result:
        payload = self.rows.get(params["directory"])
        if payload is None:
            return _Result([])
        if (
            payload.get("status") != "queued"
            or payload.get("claim_token") != params["claim_token"]
            or payload.get("worker_started_at") is None
        ):
            return _Result([])
        payload.pop("queued_at", None)
        payload.pop("claim_token", None)
        payload.pop("worker_started_at", None)
        payload["status"] = "imported"
        payload["imported_name"] = params["imported_name"]
        payload["imported_media_id"] = params["imported_media_id"]
        payload["imported_media_type"] = params["imported_media_type"]
        return _Result([(params["directory"],)])

    def _fail(self, params: dict[str, Any]) -> _Result:
        payload = self.rows.get(params["directory"])
        if payload is None:
            return _Result([])
        if (
            payload.get("status") != "queued"
            or payload.get("claim_token") != params["claim_token"]
            or payload.get("worker_started_at") is None
        ):
            return _Result([])
        payload.pop("queued_at", None)
        payload.pop("claim_token", None)
        payload.pop("worker_started_at", None)
        payload["status"] = "failed"
        payload["import_error"] = params["error"]
        return _Result([(params["directory"],)])

    def _conditional_update(self, sql: str, params: dict[str, Any]) -> _Result:
        applied: list[tuple[str]] = []
        guards_queued = "queued" in sql
        for row in _batch_rows(
            params, "reconcile_update", ("directory", "expected_payload", "payload")
        ):
            directory = row["directory"]
            expected = json.loads(row["expected_payload"])
            new_payload = json.loads(row["payload"])
            current = self.rows.get(directory)
            matched = current == expected
            blocked = bool(
                guards_queued and current and current.get("status") == "queued"
            )
            did_apply = current is not None and matched and not blocked
            self.conditional_updates.append(
                {
                    "directory": directory,
                    "expected": expected,
                    "applied": did_apply,
                }
            )
            if did_apply and current is not None:
                self.rows[directory] = new_payload
                applied.append((directory,))
        return _Result(applied)

    def _conditional_delete(self, sql: str, params: dict[str, Any]) -> _Result:
        applied: list[tuple[str]] = []
        guards_queued = "queued" in sql
        for row in _batch_rows(
            params, "reconcile_delete", ("directory", "expected_payload")
        ):
            directory = row["directory"]
            expected = json.loads(row["expected_payload"])
            current = self.rows.get(directory)
            matched = current == expected
            blocked = bool(
                guards_queued and current and current.get("status") == "queued"
            )
            did_apply = current is not None and matched and not blocked
            self.conditional_deletes.append(
                {"directory": directory, "expected": expected, "applied": did_apply}
            )
            if did_apply:
                self.rows.pop(directory, None)
                applied.append((directory,))
        return _Result(applied)

    def _conditional_insert(self, sql: str, params: dict[str, Any]) -> _Result:
        honors_existing = "NOT EXISTS" in sql and "scan_result_cache" in sql
        honors_ignored = "ignored_import_path" in sql
        inserted: list[tuple[str]] = []
        for row in _batch_rows(
            params, "reconcile_insert", ("id", "directory", "payload")
        ):
            directory = row["directory"]
            if honors_existing and directory in self.rows:
                continue
            if honors_ignored and directory in self.ignored:
                continue
            self.rows[directory] = json.loads(row["payload"])
            inserted.append((directory,))
        return _Result(inserted)

    def _execute_delete(self, stmt: Delete) -> _Result:
        if stmt.whereclause is None:
            count = len(self.rows)
            self.rows.clear()
            self.full_wipes += 1
            return _Result([], rowcount=count)
        where = str(
            stmt.whereclause.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        if where.endswith("payload ->> 'status') IS DISTINCT FROM 'queued'"):
            removed = [d for d, p in self.rows.items() if p.get("status") != "queued"]
            for directory in removed:
                del self.rows[directory]
            return _Result([], rowcount=len(removed))
        directory = stmt.compile().params["directory_1"]
        existed = self.rows.pop(directory, None) is not None
        return _Result([], rowcount=1 if existed else 0)

    def _execute_insert(
        self,
        stmt: Insert,
        params: dict[str, Any] | list[dict[str, Any]] | None,
    ) -> _Result:
        sql = str(stmt)
        if "import_batch" in sql:
            return _Result([])
        data = params if isinstance(params, list) else [params or {}]
        for row in data:
            payload = row.get("payload")
            directory = row.get("directory")
            if isinstance(directory, str) and isinstance(payload, dict):
                self.rows[directory] = dict(payload)
        return _Result([])

    def _execute_select(self, stmt: Select) -> _Result:
        sql = str(stmt)
        if "ignored_import_path" in sql:
            return _Result(sorted(self.ignored))
        if "payload->>'status'" in sql:
            rows = [
                _Row(directory, payload)
                for directory, payload in self.rows.items()
                if payload.get("status") in {"imported", "failed"}
            ]
            return _Result(rows)
        if "WHERE" in sql and "directory" in sql:
            directory = stmt.compile().params.get("directory_1")
            payload = self.rows.get(directory)
            if payload is None or not isinstance(directory, str):
                return _Result([])
            return _Result([_Row(directory, payload)])
        if "scan_result_cache" in sql:
            # Live dicts: the repository must copy them into the snapshot.
            return _Result(
                [_Row(directory, payload) for directory, payload in self.rows.items()]
            )
        msg = f"unexpected select: {sql}"
        raise AssertionError(msg)


class SimpleRun:
    def __init__(self) -> None:
        self.id = "current"
        self.state = "idle"
        self.started_at = None
        self.finished_at = None
        self.items_found = 0
        self.last_error = None
        self.run_token = None
        self.heartbeat_at = None


def _pending(name: str = "Show") -> dict[str, Any]:
    return {
        "status": "pending",
        "media_type_hint": "show",
        "detected_name": name,
        "library_name": "TV",
        "file_count": 2,
        "size_bytes": 20,
    }


def _queued(token: str, *, started: str | None = None) -> dict[str, Any]:
    payload = _pending()
    payload["status"] = "queued"
    payload["queued_at"] = "2026-10-16T00:00:00+00:00"
    payload["claim_token"] = token
    if started is not None:
        payload["worker_started_at"] = started
    return payload


def _item(directory: str, *, name: str = "Stale Show") -> ScanResult:
    return ScanResult(
        directory=directory,
        detected_name=name,
        library_name="TV",
        media_type_hint=MediaType.show,
        file_count=4,
        size_bytes=40,
    )


@asynccontextmanager
async def _session(state: _ScanState):
    try:
        yield state
        await state.commit()
    except Exception:
        await state.rollback()
        raise


@contextmanager
def _patched_scan(
    state: _ScanState,
    items: list[ScanResult],
    pause,
    *,
    auto_import: bool = False,
    show_methods: dict[str, Any] | None = None,
):
    async def scan_libraries(_ignored: set[str]) -> MagicMock:
        return MagicMock(items=items)

    @asynccontextmanager
    async def show_service():
        service = MagicMock(**(show_methods or {}))

        async def get_all_show_ids() -> list[object]:
            if pause is not None:
                await pause(ImportsRepository(db=state))
            return []

        service.get_all_show_ids = get_all_show_ids
        yield service

    @asynccontextmanager
    async def movie_service():
        service = MagicMock()
        service.get_all_movie_ids = _async_list()
        yield service

    config = MagicMock()
    config.imports.auto_import_on_scan = auto_import
    config.imports.auto_import_min_confidence = 0.9

    def rebuild() -> None:
        state.events.append("rebuild")

    with (
        patch("miramedia.config.MiraMediaConfig", return_value=config),
        patch("miramedia.database.background_session", lambda: _session(state)),
        patch("miramedia.background_services.bg_show_service", show_service),
        patch("miramedia.background_services.bg_movie_service", movie_service),
        patch("miramedia.imports.scan.scan_libraries", scan_libraries),
        patch("miramedia.imports.queue_hooks.schedule_import_queue_rebuild", rebuild),
        patch("miramedia.imports.queue_hooks.schedule_scan_queue_sync"),
    ):
        yield


def _async_list():
    async def _inner() -> list[object]:
        return []

    return _inner


async def _publish(state: _ScanState, items: list[ScanResult], pause=None) -> None:
    with _patched_scan(state, items, pause):
        await _scan_and_cache()


def _update_for(state: _ScanState, directory: str) -> dict[str, Any] | None:
    matches = [
        row for row in state.conditional_updates if row["directory"] == directory
    ]
    if not matches:
        return None
    return matches[-1]


def _assert_conditional_publish(state: _ScanState) -> None:
    assert state.full_wipes == 0
    joined = "\n".join(state.statements)
    assert "ORDER BY directory" in joined
    assert "FOR UPDATE" in joined
    assert "expected_payload::jsonb" in joined
    assert "IS DISTINCT FROM 'queued'" in joined


def test_queued_claim_survives_scan_publish_and_worker_can_finish() -> None:
    state = _ScanState({_SHOW: _pending(), _OBSOLETE: _pending("Old")})

    async def pause(repo: ImportsRepository) -> None:
        outcome = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        assert outcome.claim_token is not None
        pause.token = outcome.claim_token

    pause.token = ""

    async def run() -> None:
        await _publish(state, [_item(_SHOW), _item(_FRESH, name="Fresh")], pause)
        row = state.rows[_SHOW]
        assert row.get("claim_token") == pause.token, (
            f"scan publish erased the live claim: {row}"
        )
        assert row.get("status") == "queued"
        assert row.get("queued_at")
        assert "worker_started_at" not in row
        assert _OBSOLETE not in state.rows
        assert state.rows[_FRESH]["detected_name"] == "Fresh"
        _assert_conditional_publish(state)
        attempt = _update_for(state, _SHOW)
        assert attempt is not None, (
            "publish did not conditionally update the claimed row"
        )
        assert attempt["expected"]["status"] == "pending"
        assert attempt["applied"] is False
        repo = ImportsRepository(db=state)
        began = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=pause.token, media_type="show"
        )
        assert began.result is ScanWorkerBeginResult.started
        finished = await repo.complete_manual_scan_import(
            _SHOW, claim_token=pause.token, imported_name="Finished Show"
        )
        assert finished is True
        assert state.rows[_SHOW]["status"] == "imported"
        assert state.rows[_SHOW]["imported_name"] == "Finished Show"

    asyncio.run(run())


def test_worker_start_timestamp_and_token_survive_scan_publish() -> None:
    token = "token-started"
    held = _queued("held-token")
    state = _ScanState({_SHOW: _queued(token), _HELD: held, _OBSOLETE: _pending("Old")})

    async def pause(repo: ImportsRepository) -> None:
        began = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=token, media_type="show"
        )
        assert began.result is ScanWorkerBeginResult.started
        pause.started = began.worker_started_at

    pause.started = None

    async def run() -> None:
        await _publish(state, [_item(_SHOW)], pause)
        row = state.rows[_SHOW]
        assert row.get("claim_token") == token, (
            f"scan publish erased the worker token: {row}"
        )
        assert row.get("worker_started_at") == pause.started
        assert row.get("status") == "queued"
        assert state.rows[_HELD] == held
        assert _OBSOLETE not in state.rows
        _assert_conditional_publish(state)
        repo = ImportsRepository(db=state)
        again = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=token, media_type="show"
        )
        assert again.result is ScanWorkerBeginResult.duplicate
        finished = await repo.complete_manual_scan_import(
            _SHOW, claim_token=token, imported_name="Finished Show"
        )
        assert finished is True
        assert state.rows[_SHOW]["status"] == "imported"

    asyncio.run(run())


def test_completion_after_snapshot_wins_over_stale_pending() -> None:
    state = _ScanState({_SHOW: _pending()})

    async def pause(repo: ImportsRepository) -> None:
        outcome = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        token = outcome.claim_token
        assert token is not None
        began = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=token, media_type="show"
        )
        assert began.result is ScanWorkerBeginResult.started
        ok = await repo.complete_manual_scan_import(
            _SHOW,
            claim_token=token,
            imported_name="Finished Show",
            imported_media_id="media-1",
            imported_media_type="show",
        )
        assert ok is True
        pause.token = token

    pause.token = ""

    async def run() -> None:
        await _publish(state, [_item(_SHOW)], pause)
        row = state.rows[_SHOW]
        assert row.get("status") == "imported", (
            f"stale pending replaced the completion: {row}"
        )
        assert row.get("imported_name") == "Finished Show"
        assert row.get("imported_media_id") == "media-1"
        assert "claim_token" not in row
        _assert_conditional_publish(state)
        repo = ImportsRepository(db=state)
        again = await repo.complete_manual_scan_import(
            _SHOW, claim_token=pause.token, imported_name="Second"
        )
        assert again is False
        assert state.rows[_SHOW]["imported_name"] == "Finished Show"

    asyncio.run(run())


def test_failure_after_snapshot_wins_over_stale_pending() -> None:
    state = _ScanState({_SHOW: _pending()})

    async def pause(repo: ImportsRepository) -> None:
        outcome = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        token = outcome.claim_token
        assert token is not None
        began = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=token, media_type="show"
        )
        assert began.result is ScanWorkerBeginResult.started
        ok = await repo.fail_manual_scan_import(
            _SHOW, claim_token=token, error="disk full"
        )
        assert ok is True
        pause.token = token

    pause.token = ""

    async def run() -> None:
        await _publish(state, [_item(_SHOW)], pause)
        row = state.rows[_SHOW]
        assert row.get("status") == "failed", (
            f"stale pending replaced the failure: {row}"
        )
        assert row.get("import_error") == "disk full"
        assert "claim_token" not in row
        _assert_conditional_publish(state)
        repo = ImportsRepository(db=state)
        again = await repo.fail_manual_scan_import(
            _SHOW, claim_token=pause.token, error="later"
        )
        assert again is False
        assert state.rows[_SHOW]["import_error"] == "disk full"

    asyncio.run(run())


def test_ignore_or_removal_during_scan_is_not_resurrected() -> None:
    state = _ScanState({_SHOW: _pending()})

    async def pause(repo: ImportsRepository) -> None:
        outcome = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        assert outcome.claim_token is not None
        pause.token = outcome.claim_token
        began = await repo.begin_manual_scan_worker(
            _SHOW, claim_token=pause.token, media_type="show"
        )
        assert began.result is ScanWorkerBeginResult.started
        removed = await repo.delete_scan_cache_entry(_SHOW)
        assert removed is True
        state.ignored.add(_IGNORED)

    pause.token = ""

    async def run() -> None:
        await _publish(
            state,
            [
                _item(_SHOW),
                _item(_IGNORED, name="Ignored"),
                _item(_FRESH, name="Fresh"),
            ],
            pause,
        )
        assert state.scan_run.state == "done", state.scan_run.last_error
        _assert_conditional_publish(state)
        assert "ignored_import_path" in "\n".join(state.statements)
        assert _SHOW not in state.rows, (
            f"scan resurrected a removed claim: {state.rows.get(_SHOW)}"
        )
        assert _IGNORED not in state.rows, (
            f"scan resurrected an ignored path: {state.rows.get(_IGNORED)}"
        )
        assert state.rows[_FRESH]["status"] == "pending"
        assert state.scan_run.items_found == 3
        assert all(
            payload.get("status") != "imported" for payload in state.rows.values()
        )
        repo = ImportsRepository(db=state)
        finished = await repo.complete_manual_scan_import(
            _SHOW, claim_token=pause.token, imported_name="Counted Done"
        )
        assert finished is False
        assert _SHOW not in state.rows

    asyncio.run(run())


def test_obsolete_rows_are_removed_and_new_discoveries_are_added() -> None:
    kept = {
        "status": "imported",
        "imported_name": "Kept Show",
        "file_count": 2,
        "size_bytes": 20,
        "media_type_hint": "show",
    }
    state = _ScanState(
        {_OBSOLETE: _pending("Old"), _SHOW: kept, _STILL: _pending("Still")}
    )

    async def run() -> None:
        await _publish(
            state,
            [_item(_FRESH, name="Fresh"), _item(_STILL, name="Still")],
            pause=None,
        )
        assert state.scan_run.state == "done", state.scan_run.last_error
        _assert_conditional_publish(state)
        assert _OBSOLETE not in state.rows
        assert state.rows[_FRESH]["detected_name"] == "Fresh"
        assert state.rows[_FRESH]["status"] == "pending"
        assert state.rows[_STILL]["status"] == "pending"
        assert state.rows[_STILL]["file_count"] == 4
        assert state.rows[_STILL]["detected_name"] == "Still"
        still = _update_for(state, _STILL)
        assert still is not None
        assert still["applied"] is True
        assert state.rows[_SHOW]["status"] == "imported"
        assert state.rows[_SHOW]["imported_name"] == "Kept Show"
        assert state.events.count("rebuild") == 1
        rebuild_at = state.events.index("rebuild")
        assert state.events[rebuild_at - 1] == "commit"

    asyncio.run(run())


def test_admin_cache_clear_keeps_queued_imports() -> None:
    waiting = _queued("token-waiting")
    running = _queued("token-running", started="2026-10-16T00:00:01+00:00")
    no_status = {"detected_name": "Old payload"}
    state = _ScanState(
        {
            _SHOW: running,
            _HELD: waiting,
            _STILL: _pending("Still"),
            _FRESH: {**_pending("Done"), "status": "imported"},
            _OBSOLETE: no_status,
        }
    )
    repo = ImportsRepository(db=state)

    async def run() -> None:
        with (
            patch("miramedia.imports.queue_hooks.schedule_import_queue_rebuild"),
            patch("miramedia.imports.queue_hooks.schedule_scan_queue_sync"),
        ):
            await repo.replace_scan_cache([])
            assert state.rows == {_SHOW: running, _HELD: waiting}
            finished = await repo.complete_manual_scan_import(
                _SHOW, claim_token="token-running", imported_name="Finished Show"
            )
            assert finished is True
            await repo.replace_scan_cache([])
        assert state.rows == {_HELD: waiting}

    asyncio.run(run())


def test_plan_preserves_active_claims_and_merges_discoveries() -> None:
    from miramedia.imports.repository import plan_scan_cache_reconciliation

    queued = {
        "status": "queued",
        "claim_token": "t",
        "queued_at": "2026-10-16T00:00:00+00:00",
    }
    pending = {"status": "pending", "file_count": 1}
    same = {"status": "pending", "file_count": 2}
    obsolete = {"status": "pending"}
    snapshot = {
        "/queued": queued,
        "/pending": pending,
        "/obsolete": obsolete,
        "/same": same,
    }
    discovered = [
        ("/queued", {"status": "imported", "imported_name": "Nope"}),
        ("/pending", {"status": "pending", "file_count": 9}),
        ("/same", same),
        ("/new", {"status": "pending", "file_count": 1}),
    ]
    plan = plan_scan_cache_reconciliation(snapshot, discovered)
    assert plan.updates == (("/pending", pending, discovered[1][1]),)
    assert plan.deletes == (("/obsolete", obsolete),)
    assert plan.inserts == (("/new", discovered[3][1]),)
    assert all(
        item[0] != "/queued" for item in (*plan.updates, *plan.deletes, *plan.inserts)
    )


def test_reconcile_sql_guards_claims_ignores_and_lock_order() -> None:
    from miramedia.imports.repository import (
        RECONCILE_DELETE_SCAN_CACHE_SQL,
        RECONCILE_INSERT_SCAN_CACHE_SQL,
        RECONCILE_LOCK_SCAN_CACHE_SQL,
        RECONCILE_UPDATE_SCAN_CACHE_SQL,
    )

    assert "ORDER BY directory" in RECONCILE_LOCK_SCAN_CACHE_SQL
    assert "FOR UPDATE" in RECONCILE_LOCK_SCAN_CACHE_SQL
    for sql in (RECONCILE_UPDATE_SCAN_CACHE_SQL, RECONCILE_DELETE_SCAN_CACHE_SQL):
        assert "expected_payload::jsonb" in sql
        assert "IS DISTINCT FROM 'queued'" in sql
    assert "NOT EXISTS" in RECONCILE_INSERT_SCAN_CACHE_SQL
    assert "scan_result_cache" in RECONCILE_INSERT_SCAN_CACHE_SQL
    assert "ignored_import_path" in RECONCILE_INSERT_SCAN_CACHE_SQL


def _matched_item(directory: str) -> ScanResult:
    item = _item(directory, name="Matched Show")
    item.candidates = [
        ScanCandidate(
            media_type=MediaType.show,
            media_id=uuid.uuid4(),
            media_name="Matched Show",
            confidence=1.0,
        )
    ]
    return item


async def _auto_import(
    state: _ScanState,
    items: list[ScanResult],
    *,
    pause=None,
    during_import=None,
    ok: bool = True,
) -> list[str]:
    """Scan with automatic import on and return the folders that it imported."""
    imported: list[str] = []

    async def get_show_by_id(show_id: uuid.UUID) -> SimpleNamespace:
        return SimpleNamespace(id=show_id, name="Matched Show")

    async def import_directory(*, show: object, source_directory: Path) -> bool:  # noqa: ARG001
        imported.append(str(source_directory))
        if during_import is not None:
            await during_import(ImportsRepository(db=state))
        return ok

    with (
        _patched_scan(
            state,
            items,
            pause,
            auto_import=True,
            show_methods={
                "get_show_by_id": get_show_by_id,
                "import_show_from_directory": import_directory,
            },
        ),
        patch("miramedia.imports.followup.run_post_import_completion", AsyncMock()),
    ):
        await _scan_and_cache()
    assert state.scan_run.state == "done", state.scan_run.last_error
    return imported


def test_auto_import_skips_folder_queued_before_snapshot() -> None:
    queued = _queued("user-token")
    state = _ScanState({_SHOW: queued, _STILL: _pending("Still")})

    imported = asyncio.run(
        _auto_import(state, [_matched_item(_SHOW), _matched_item(_STILL)])
    )

    assert imported == [_STILL]
    assert state.rows[_SHOW] == queued


@pytest.mark.parametrize("outcome", ["queued", "imported", "ignored"])
def test_auto_import_skips_folder_that_user_handled_after_snapshot(
    outcome: str,
) -> None:
    state = _ScanState({_SHOW: _pending()})

    async def pause(repo: ImportsRepository) -> None:
        claim = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        assert claim.claim_token is not None
        if outcome == "imported":
            await repo.begin_manual_scan_worker(
                _SHOW, claim_token=claim.claim_token, media_type="show"
            )
            await repo.complete_manual_scan_import(
                _SHOW, claim_token=claim.claim_token, imported_name="User Pick"
            )
        elif outcome == "ignored":
            await repo.delete_scan_cache_entry(_SHOW)

    imported = asyncio.run(_auto_import(state, [_matched_item(_SHOW)], pause=pause))

    assert imported == []
    if outcome == "ignored":
        assert _SHOW not in state.rows
    else:
        assert state.rows[_SHOW]["status"] == outcome


@pytest.mark.parametrize(("ok", "status"), [(True, "imported"), (False, "failed")])
def test_user_cannot_queue_folder_while_auto_import_runs(ok: bool, status: str) -> None:
    state = _ScanState({_SHOW: {"directory": _SHOW, **_pending()}})
    claims: list[ScanClaimResult] = []

    async def user_clicks_import(repo: ImportsRepository) -> None:
        claim = await repo.claim_scan_cache_row(_SHOW, media_type="show")
        claims.append(claim.result)

    imported = asyncio.run(
        _auto_import(
            state, [_matched_item(_SHOW)], during_import=user_clicks_import, ok=ok
        )
    )

    assert imported == [_SHOW]
    assert claims == [ScanClaimResult.not_eligible]
    row = state.rows[_SHOW]
    assert row["status"] == status
    # The next scan compares these counts with the folder on disk.
    assert (row["file_count"], row["size_bytes"]) == (4, 40)
    assert "claim_token" not in row


def test_auto_import_repeats_import_when_the_media_was_deleted() -> None:
    gone = {
        **_pending(),
        "status": "imported",
        "imported_media_id": str(uuid.uuid4()),
        "imported_media_type": "show",
    }
    state = _ScanState({_SHOW: gone})

    imported = asyncio.run(
        _auto_import(state, [_matched_item(_SHOW), _matched_item(_FRESH)])
    )

    assert imported == [_SHOW, _FRESH]
    assert state.rows[_SHOW]["imported_media_id"] != gone["imported_media_id"]
    assert state.rows[_FRESH]["status"] == "imported"
