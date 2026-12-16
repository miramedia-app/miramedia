"""Import-queue search on PostgreSQL 17: parity, snapshot, migration and cost.

The match oracle is a fixed Node script mirroring the former browser matcher
(trim + ``toLowerCase`` + per-field ``includes``); the
Python implementation under test never judges itself. Set
``MM681_EVIDENCE_PATH`` to append JSON-lines metrics (EXPLAIN plans, timings,
sizes) for the verification report.
"""

from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, delete, event, insert, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.file_status import ImportOutcome
from miramedia.imports.models import ImportQueueItem
from miramedia.imports.queue.projector import ImportQueueItemLike, project_queue_rows
from miramedia.imports.queue.sync import _list_queue_statement, list_queue_page
from miramedia.imports.schemas import (
    ImportTab,
    IntegrityImportItem,
    MediaImportItem,
    PaginatedImports,
    ScanImportItem,
    ScanResult,
    TorrentImportItem,
)
from miramedia.imports.service import _IMPORT_ITEM_ADAPTER, ImportsService
from miramedia.torrents.schemas import (
    ImportFileDetail,
    ImportProgress,
    ImportStatusEntry,
    IntegrityMismatch,
    MediaType,
    Quality,
    TorrentId,
    TorrentMediaContext,
    TorrentStatus,
)
from tests.integration._db_url import (
    alembic_sync_url,
    assert_safe_integration_database,
    integration_database_url,
)
from tests.pg_disposable import (
    DisposableDatabaseRejectedError,
    database_name_from_url,
    validate_disposable_database_name,
)

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CORPUS = json.loads(
    (_REPO_ROOT / "tests" / "fixtures" / "import_queue_search_cases.json").read_text(
        encoding="utf-8"
    )
)
_REVISION = "d0e1f2a3b4c5"
_PREDECESSOR = "c9d0e1f2a3b4"
_KINDS = ("torrent", "media", "integrity", "scan")
_TABS = tuple(ImportTab)
_WORDS = ("alpha", "beta", "gamma")
_BASE_TS = datetime(2026, 1, 1, tzinfo=UTC)
_WALK_LIMIT = 200
_CEILING_MS = 250.0

# Mirrors the JavaScript oracle in web/src/hooks/use-imports-search.test.tsx.
_ORACLE_JS = r"""
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
function fields(it) {
  if (it.kind === "torrent") return [it.entry.torrent_title, it.entry.media?.media_name ?? ""];
  if (it.kind === "media") return [it.media_name, it.torrent_title];
  if (it.kind === "integrity") return [it.mismatch.media_title, it.mismatch.path ?? ""];
  return [it.result.detected_name, it.result.directory];
}
const out = input.queries.map((raw) => {
  const q = raw.trim().toLowerCase();
  return input.items.map((it) => q === "" || fields(it).some((f) => f.toLowerCase().includes(q)));
});
process.stdout.write(JSON.stringify(out));
"""


# ---- disposable database guard ----------------------------------------------


@pytest.fixture(scope="session")
def integration_db_url() -> str:
    """Stricter than the shared fixture: explicit test URL, no opt-out flag.

    Runs before the session engine can migrate or truncate anything.
    """
    raw = os.environ.get("MIRAMEDIA_TEST_DATABASE_URL", "").strip()
    if not raw:
        pytest.fail(
            "import-queue search parity requires MIRAMEDIA_TEST_DATABASE_URL "
            "pointing at a disposable PostgreSQL 17 database"
        )
    try:
        validate_disposable_database_name(database_name_from_url(raw))
    except DisposableDatabaseRejectedError as exc:
        pytest.fail(str(exc))
    url = integration_database_url()
    assert_safe_integration_database(url)
    return url


@pytest.fixture
def sync_url(integration_db_url: str) -> str:
    return alembic_sync_url(integration_db_url)


# ---- synthetic data ----------------------------------------------------------


def _ts(i: int) -> datetime:
    # Repeats every 37 rows so equal-timestamp ties occur at every scale.
    return _BASE_TS - timedelta(minutes=i % 37)


def _title(i: int) -> str:
    return f"Synthetic {_WORDS[i % 3].title()} N{i:06d}Q"


def _torrent(i: int) -> TorrentImportItem:
    # i % 4: 0 ambiguous (review), 1 failed_io (retry), 2 both, 3 pending (all only)
    variant = i % 4
    files = []
    if variant in (1, 2):
        files.append(
            ImportFileDetail(
                media_label="E01",
                quality=Quality.hd,
                import_status=ImportOutcome.failed_io,
                import_error="needle synthetic io",
            )
        )
    entry = ImportStatusEntry(
        torrent_id=TorrentId(uuid.UUID(int=i + 1)),
        torrent_title=f"{_title(i)}.Release",
        torrent_status=TorrentStatus.finished,
        source_dir=f"/synthetic/source/needle{i}",
        media=(
            TorrentMediaContext(
                media_type="show",
                media_id=uuid.UUID(int=i + 1),
                media_name=f"Show {_WORDS[(i + 1) % 3]}",
            )
            if i % 2
            else None
        ),
        progress=ImportProgress(
            total=2,
            ambiguous=1 if variant in (0, 2) else 0,
            pending=1,
            last_attempt_at=_ts(i),
        ),
        files=files,
    )
    return TorrentImportItem(id=f"t{i:06d}", entry=entry)


def _media(i: int) -> MediaImportItem:
    return MediaImportItem(
        id=f"m{i:06d}",
        media_type=MediaType.movie,
        media_name=_title(i),
        torrent_title=f"Film.{_WORDS[(i + 1) % 3]}.Release" if i % 2 else "",
        source_dir=f"/synthetic/needle{i}",
        imported_at=_ts(i),
        progress=ImportProgress(total=1, imported=1),
        files=[],
    )


def _integrity(i: int) -> IntegrityImportItem:
    return IntegrityImportItem(
        id=f"i{i:06d}",
        mismatch=IntegrityMismatch(
            file_id=uuid.UUID(int=i + 1),
            media_type="show",
            media_title=_title(i),
            episode="S01E01",
            path=f"/synthetic/{_WORDS[(i + 1) % 3]}/f{i}.mkv" if i % 2 else None,
            quality=Quality.hd,
            variant_tag="needle",
            import_error="needle hash mismatch",
            detected_at=_ts(i),
        ),
    )


def _scan(i: int) -> ScanImportItem:
    return ScanImportItem(
        id=f"s{i:06d}",
        result=ScanResult(
            directory=f"/synthetic/{_WORDS[(i + 1) % 3]}/d{i:06d}",
            detected_name=_title(i),
            library_name="needle",
            status="imported" if i % 3 == 0 else "pending",
            imported_name="needle",
        ),
    )


_BUILDERS: dict[str, Callable[[int], ImportQueueItemLike]] = {
    "torrent": _torrent,
    "media": _media,
    "integrity": _integrity,
    "scan": _scan,
}


def _service() -> ImportsService:
    return ImportsService(
        repository=MagicMock(),
        torrent_service=MagicMock(),
        show_service=MagicMock(),
        movie_service=MagicMock(),
    )


def _rows(items: list[ImportQueueItemLike], *, tie: bool = False) -> list[dict]:
    """Projected rows with deterministic sort_at (scan rows otherwise use now())."""
    service = _service()
    rows: list[dict] = []
    for n, item in enumerate(items):
        for row in project_queue_rows(service, item).values():
            row["sort_at"] = _BASE_TS if tie else _ts(n)
            rows.append(row)
    return rows


async def _seed(db: AsyncSession, rows: list[dict]) -> None:
    for start in range(0, len(rows), 1000):
        await db.execute(insert(ImportQueueItem.__table__), rows[start : start + 1000])
    await db.commit()


# ---- oracle ------------------------------------------------------------------


def _oracle_matches(payloads: list[dict], queries: list[str]) -> list[list[bool]]:
    proc = subprocess.run(  # noqa: S603
        ["node", "-e", _ORACLE_JS],
        input=json.dumps({"items": payloads, "queries": queries}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _order_key(row: dict) -> tuple:
    return (row["bucket_rank"], -row["sort_at"].timestamp(), row["kind"], row["ref_id"])


def _expected(
    rows: list[dict], matches: list[bool], *, tab: ImportTab, superuser: bool
) -> list[tuple[str, str]]:
    keep = [
        row
        for row, hit in zip(rows, matches, strict=True)
        if hit and row["tab"] == tab.value and (superuser or row["kind"] != "integrity")
    ]
    return [(r["kind"], r["ref_id"]) for r in sorted(keep, key=_order_key)]


async def _walk(
    db: AsyncSession, *, tab: ImportTab, superuser: bool, q: str
) -> tuple[list[tuple[str, str]], set[int], list[dict]]:
    ids: list[tuple[str, str]] = []
    totals: set[int] = set()
    payloads: list[dict] = []
    offset = 0
    while True:
        page, total, _bootstrapped = await list_queue_page(
            db,
            tab=tab,
            offset=offset,
            limit=_WALK_LIMIT,
            include_integrity=superuser,
            q=q,
        )
        assert len(page) <= _WALK_LIMIT
        totals.add(total)
        payloads.extend(page)
        ids.extend((p["kind"], p["id"]) for p in page)
        offset += _WALK_LIMIT
        if offset >= total:
            # One request past the end keeps the filtered total.
            past, past_total, _ = await list_queue_page(
                db,
                tab=tab,
                offset=total + _WALK_LIMIT,
                limit=_WALK_LIMIT,
                include_integrity=superuser,
                q=q,
            )
            assert past == []
            totals.add(past_total)
            return ids, totals, payloads


def _assert_parity(
    run_async: Callable,
    db: AsyncSession,
    rows: list[dict],
    queries: list[str],
) -> None:
    matrix = _oracle_matches([r["payload"] for r in rows], queries)
    for q, matches in zip(queries, matrix, strict=True):
        for tab in _TABS:
            for superuser in (False, True):
                expected = _expected(rows, matches, tab=tab, superuser=superuser)
                ids, totals, payloads = run_async(
                    _walk(db, tab=tab, superuser=superuser, q=q)
                )
                label = f"q={q!r} tab={tab.value} superuser={superuser}"
                assert ids == expected, label
                assert totals == {len(expected)}, label
                assert len(set(ids)) == len(ids), label
                if not superuser:
                    assert all(p["kind"] != "integrity" for p in payloads), label


def _queries(n: int) -> list[str]:
    queries = ["zz-no-match", "synthetic", "  BeTa ", "needle", ""]
    if n:
        queries.append(f"n{n // 2:06d}q")
    return queries


# ---- parity ------------------------------------------------------------------


@pytest.mark.parametrize("size", [0, 1, 50, 200, 1000, 10000])
@pytest.mark.parametrize("kind", _KINDS)
def test_single_kind_parity(
    run_async: Callable, db: AsyncSession, kind: str, size: int
) -> None:
    rows = _rows([_BUILDERS[kind](i) for i in range(size)])
    run_async(_seed(db, rows))
    _assert_parity(run_async, db, rows, _queries(size))


def test_mixed_kinds_parity(run_async: Callable, db: AsyncSession) -> None:
    items = [_BUILDERS[k](i) for i in range(1000) for k in _KINDS]
    rows = _rows(items)
    run_async(_seed(db, rows))
    _assert_parity(run_async, db, rows, _queries(1000))


def test_equal_timestamp_ties_use_kind_then_ref(
    run_async: Callable, db: AsyncSession
) -> None:
    items = [_BUILDERS[_KINDS[i % 4]](i) for i in range(20)]
    rows = _rows(items, tie=True)
    run_async(_seed(db, rows))
    _assert_parity(run_async, db, rows, ["synthetic", "beta"])


def test_compatibility_corpus(run_async: Callable, db: AsyncSession) -> None:
    items = []
    for n, case in enumerate(_CORPUS["matches"]):
        payload = {**case["item"], "id": f"c{n:04d}"}
        items.append(_IMPORT_ITEM_ADAPTER.validate_python(payload))
    rows = _rows(items)
    run_async(_seed(db, rows))
    for n, case in enumerate(_CORPUS["matches"]):
        ids, _, _ = run_async(_walk(db, tab=ImportTab.all, superuser=True, q=case["q"]))
        hit = (case["item"]["kind"], f"c{n:04d}") in ids
        assert hit is case["expected"], case["name"]


# ---- statement snapshot --------------------------------------------------------


def test_in_flight_statement_reads_one_snapshot(
    run_async: Callable, db: AsyncSession, sync_url: str
) -> None:
    items: list[ImportQueueItemLike] = [_scan(i) for i in range(1, 1001)]
    rows = _rows(items)
    run_async(_seed(db, rows))
    run_async(db.close())

    # A newer pending (Review) "beta" row sorts first on page 1, and the deleted
    # row is the current first match, so both changes show on page 1.
    added = _scan(1).model_copy(update={"id": "s999999"})
    added_rows = _rows([added])
    for row in added_rows:
        row["sort_at"] = _BASE_TS + timedelta(days=1)
    q, tab = "beta", ImportTab.all
    stmt = _list_queue_statement(
        tab=tab, offset=0, limit=50, include_integrity=False, needle=q
    )

    def state(all_rows: list[dict]) -> tuple[int, list[tuple[str, str]]]:
        (matches,) = _oracle_matches([r["payload"] for r in all_rows], [q])
        expected = _expected(all_rows, matches, tab=tab, superuser=False)
        return len(expected), expected[:50]

    old_total, old_page = state(rows)
    removed = old_page[0]
    new_rows = [r for r in rows if (r["kind"], r["ref_id"]) != removed] + added_rows
    new_total, new_page = state(new_rows)
    assert (old_total, old_page) != (new_total, new_page)
    assert new_page[0] == ("scan", "s999999")

    engine = create_engine(sync_url)
    try:
        with engine.connect() as reader, engine.connect() as writer:
            # A server-side cursor fixes the statement snapshot at DECLARE;
            # the writer commits while the statement is still being read.
            reader_tx = reader.begin()
            result = reader.execution_options(
                stream_results=True, max_row_buffer=1
            ).execute(stmt)
            first = result.fetchmany(1)
            with writer.begin():
                writer.execute(insert(ImportQueueItem.__table__), added_rows)
                writer.execute(
                    delete(ImportQueueItem).where(
                        ImportQueueItem.kind == removed[0],
                        ImportQueueItem.ref_id == removed[1],
                    )
                )
            in_flight = [*first, *result.fetchall()]
            reader_tx.rollback()
        seen = (
            int(in_flight[0].total),
            [(p["kind"], p["id"]) for p in (r.payload for r in in_flight) if p],
        )
        assert seen in ((old_total, old_page), (new_total, new_page))

        with engine.connect() as after:
            fresh = after.execute(stmt).all()
        assert (
            int(fresh[0].total),
            [(r.payload["kind"], r.payload["id"]) for r in fresh],
        ) == (new_total, new_page)
    finally:
        engine.dispose()


# ---- migration -----------------------------------------------------------------


def _alembic(sync_url: str, *args: str) -> None:
    validate_disposable_database_name(database_name_from_url(sync_url))
    proc = subprocess.run(  # noqa: S603
        ["uv", "run", "--python", "3.13", "--no-sync", "alembic", *args],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "DATABASE_URL": sync_url},
    )
    assert proc.returncode == 0, f"alembic {' '.join(args)} failed:\n{proc.stderr}"


def _repo_head() -> str:
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "alembic"))
    (head,) = ScriptDirectory.from_config(cfg).get_heads()
    return head


def _scalar(sync_url: str, sql: str, params: dict | None = None) -> Any:
    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            return conn.execute(text(sql), params or {}).scalar()
    finally:
        engine.dispose()


def test_populated_upgrade_rebuilds_derived_rows_only(sync_url: str) -> None:
    head = _repo_head()
    try:
        _alembic(sync_url, "downgrade", _PREDECESSOR)
        engine = create_engine(sync_url)
        try:
            with engine.begin() as conn:
                for n in range(3):
                    conn.execute(
                        text(
                            "INSERT INTO import_queue_item "
                            "(id, kind, ref_id, tab, bucket_rank, sort_at, payload) "
                            "VALUES (:id, 'scan', :ref, 'all', 0, now(), "
                            "CAST(:payload AS jsonb))"
                        ),
                        {"id": uuid.uuid4(), "ref": f"old{n}", "payload": "{}"},
                    )
                conn.execute(
                    text(
                        "INSERT INTO ignored_import_path (id, path, created_at) "
                        "VALUES (:id, '/synthetic/ignored', now())"
                    ),
                    {"id": uuid.uuid4()},
                )
                conn.execute(
                    text(
                        "INSERT INTO scan_result_cache "
                        "(id, directory, payload, scanned_at) "
                        "VALUES (:id, '/synthetic/scan', CAST('{}' AS jsonb), now())"
                    ),
                    {"id": uuid.uuid4()},
                )
        finally:
            engine.dispose()

        _alembic(sync_url, "upgrade", _REVISION)
        assert _scalar(sync_url, "SELECT count(*) FROM import_queue_item") == 0
        assert _scalar(sync_url, "SELECT count(*) FROM ignored_import_path") == 1
        assert _scalar(sync_url, "SELECT count(*) FROM scan_result_cache") == 1
        engine = create_engine(sync_url)
        try:
            with engine.connect() as conn:
                column = conn.execute(
                    text(
                        "SELECT data_type, udt_name, is_nullable, column_default "
                        "FROM information_schema.columns "
                        "WHERE table_name = 'import_queue_item' "
                        "AND column_name = 'search_fields'"
                    )
                ).one()
        finally:
            engine.dispose()
        assert tuple(column) == ("ARRAY", "_text", "NO", None)
    finally:
        _alembic(sync_url, "upgrade", "head")
        assert _scalar(sync_url, "SELECT version_num FROM alembic_version") == head


def test_old_writer_insert_is_rejected(
    run_async: Callable, db: AsyncSession, sync_url: str
) -> None:
    run_async(_seed(db, _rows([_scan(1)])))
    run_async(db.close())
    before = _scalar(sync_url, "SELECT count(*) FROM import_queue_item")
    assert before == 2  # review + all

    engine = create_engine(sync_url)
    try:
        with pytest.raises(IntegrityError) as excinfo, engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO import_queue_item "
                    "(id, kind, ref_id, tab, bucket_rank, sort_at, payload) "
                    "VALUES (:id, 'scan', 'old-writer', 'all', 0, now(), "
                    "CAST('{}' AS jsonb))"
                ),
                {"id": uuid.uuid4()},
            )
    finally:
        engine.dispose()
    assert getattr(excinfo.value.orig, "sqlstate", None) == "23502"
    assert _scalar(sync_url, "SELECT count(*) FROM import_queue_item") == before


# ---- cost ----------------------------------------------------------------------


def _evidence(record: dict) -> None:
    path = os.environ.get("MM681_EVIDENCE_PATH")
    line = json.dumps(record, default=str)
    print(line)  # noqa: T201 — surfaced with pytest -s for the report
    if path:
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


@pytest.fixture
def statement_counter(db: AsyncSession) -> Iterator[list[str]]:
    statements: list[str] = []
    engine = db.bind.sync_engine  # type: ignore[union-attr]

    def record(*args: Any) -> None:
        statements.append(args[2])

    event.listen(engine, "before_cursor_execute", record)
    yield statements
    event.remove(engine, "before_cursor_execute", record)


def test_cost_ceiling_on_10000_tab_rows(
    run_async: Callable,
    db: AsyncSession,
    sync_url: str,
    statement_counter: list[str],
) -> None:
    version = int(_scalar(sync_url, "SHOW server_version_num"))
    assert 170000 <= version < 180000, f"PostgreSQL 17 required, got {version}"
    _evidence(
        {
            "metric": "environment",
            "server_version": _scalar(sync_url, "SELECT version()"),
        }
    )

    size = 10000
    items: list[ImportQueueItemLike] = [_scan(3 * i + 1) for i in range(size)]
    rows = _rows(items)
    run_async(_seed(db, rows))
    tab_rows = sum(1 for r in rows if r["tab"] == ImportTab.review.value)
    assert tab_rows == size

    needles = {"one-row": f"n{3 * (size // 2) + 1:06d}q", "match-all": "synthetic"}
    engine = create_engine(sync_url)
    try:
        for label, needle in needles.items():
            # Warm list request: one statement for filter + count + page.
            statement_counter.clear()
            started = time.perf_counter()
            payloads, total, _bootstrapped = run_async(
                list_queue_page(db, tab=ImportTab.review, offset=0, limit=50, q=needle)
            )
            first_ms = (time.perf_counter() - started) * 1000
            assert len(statement_counter) == 1
            response = PaginatedImports(
                items=[_IMPORT_ITEM_ADAPTER.validate_python(p) for p in payloads],
                total=total,
                offset=0,
                limit=50,
            )

            stmt = _list_queue_statement(
                tab=ImportTab.review,
                offset=0,
                limit=50,
                include_integrity=False,
                needle=needle,
            )
            compiled = stmt.compile(dialect=engine.dialect)
            runs: list[float] = []
            plans: list[Any] = []
            with engine.connect() as conn:
                for _ in range(3):
                    plan = conn.exec_driver_sql(
                        f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {compiled}",
                        compiled.params,
                    ).scalar()
                    plans.append(plan)
                    runs.append(float(plan[0]["Execution Time"]))
            median = statistics.median(runs)
            _evidence(
                {
                    "metric": "list_search",
                    "needle": label,
                    "tab_rows": tab_rows,
                    "matched_total": total,
                    "list_requests_new": 1,
                    "list_requests_old_calculated": max(1, math.ceil(tab_rows / 200)),
                    "sql_statements_warm": len(statement_counter),
                    "service_first_page_ms_db_and_python": round(first_ms, 2),
                    "response_bytes_serialized": len(response.model_dump_json()),
                    "explain_execution_ms": runs,
                    "explain_median_ms": median,
                    "explain_plan": plans[-1],
                }
            )
            assert median <= _CEILING_MS, f"{label}: median {median} ms"
    finally:
        engine.dispose()
