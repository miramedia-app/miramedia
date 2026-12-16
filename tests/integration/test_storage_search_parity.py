"""Storage search on PostgreSQL 17: G1-G4 parity gates."""

from __future__ import annotations

import asyncio
import json
import os
import random
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Integer, delete, func, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.file_status import ImportOutcome
from miramedia.movies.models import MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.shows.models import EpisodeFile
from miramedia.shows.repository import ShowRepository
from miramedia.storage.repository import StorageHealthRepository, _episode_label_expr
from miramedia.storage.service import StorageHealthService
from miramedia.torrents.schemas import Quality
from tests.integration._db_url import (
    alembic_sync_url,
    assert_safe_integration_database,
    integration_database_url,
)
from tests.integration.storage_search_seed import (
    SYNTHETIC_TORRENT_ID,
    expected_generated_walk_keys,
    format_key,
    isolated_storage_config,
    seed_corpus,
    seed_generated,
)
from tests.pg_disposable import (
    DisposableDatabaseRejectedError,
    database_name_from_url,
    validate_disposable_database_name,
)

pytestmark = pytest.mark.integration

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = json.loads(
    (_REPO / "tests/fixtures/storage_search_cases.json").read_text(encoding="utf-8")
)
_WALK_SIZES = (0, 1, 50, 100, 101, 1000)
_WALK_LIMIT = 100


def _parse_storage_key(key: str) -> tuple[str, uuid.UUID]:
    kind, raw = key.split(":", 1)
    return kind, uuid.UUID(raw)


def _storage_service(
    db: AsyncSession,
    tmp_path: Path,
    *,
    repository: StorageHealthRepository | None = None,
) -> StorageHealthService:
    cfg = isolated_storage_config(tmp_path)
    repo = repository or StorageHealthRepository(db)
    return StorageHealthService(
        db,
        show_repository=ShowRepository(db),
        movie_repository=MovieRepository(db),
        repository=repo,
        config=cfg,
    )


class _DropAfterPaginateRepository:
    """Delete corpus rows after key selection, before hydration loads them."""

    def __init__(
        self,
        inner: StorageHealthRepository,
        *,
        drop_keys: list[str],
        delete_keys: Callable[[list[str]], Any],
    ) -> None:
        self._inner = inner
        self._drop_keys = drop_keys
        self._delete_keys = delete_keys

    async def paginate_keys(self, *args: Any, **kwargs: Any) -> Any:
        page = await self._inner.paginate_keys(*args, **kwargs)
        if self._drop_keys:
            await self._delete_keys(self._drop_keys)
        return page

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _item_keys(page: Any) -> list[str]:
    return [format_key(item.media_type, item.file_id) for item in page.items]


@pytest.fixture(scope="session")
def integration_db_url() -> str:
    raw = os.environ.get("MIRAMEDIA_TEST_DATABASE_URL", "").strip()
    if not raw:
        pytest.fail(
            "storage search parity requires MIRAMEDIA_TEST_DATABASE_URL "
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


def _scalar(sync_url: str, sql: str) -> str:
    from sqlalchemy import create_engine

    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            return str(conn.execute(text(sql)).scalar_one())
    finally:
        engine.dispose()


def test_g1_icu_collation_and_environment(sync_url: str) -> None:
    icu_count = int(
        _scalar(
            sync_url,
            "SELECT count(*) FROM pg_collation WHERE collname='und-x-icu' AND collprovider='i'",
        )
    )
    assert icu_count == 1
    version_num = int(_scalar(sync_url, "SHOW server_version_num"))
    assert version_num >= 170000
    encoding = _scalar(
        sync_url,
        "SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname=current_database()",
    )
    assert encoding == "UTF8"
    lowered = _scalar(
        sync_url,
        "SELECT lower(U&'\\0130\\039F\\0394\\039F\\03A3' COLLATE \"und-x-icu\")",
    )
    codepoints = " ".join(f"{ord(ch):04X}" for ch in lowered)
    assert codepoints == "0069 0307 03BF 03B4 03BF 03C2"
    meta = _scalar(
        sync_url,
        "SELECT version() || ' | ' || datcollate || ' | ' || datctype || ' | ' || "
        "datlocprovider::text FROM pg_database WHERE datname=current_database()",
    )
    collversion = _scalar(
        sync_url,
        "SELECT collversion FROM pg_collation WHERE collname='und-x-icu' AND collprovider='i'",
    )
    assert collversion
    assert "PostgreSQL" in meta


async def _selected_keys(
    db: AsyncSession,
    *,
    q: str | None = None,
    offset: int = 0,
    limit: int = 100,
    state: str | None = None,
    media_type: str | None = None,
) -> tuple[list[str], int]:
    repo = StorageHealthRepository(db)
    page = await repo.paginate_keys(
        offset=offset,
        limit=limit,
        q=q,
        state=state,  # type: ignore[arg-type]
        media_type=media_type,  # type: ignore[arg-type]
    )
    keys = [format_key(k.media_type, k.file_id) for k in page.keys]
    return keys, page.total


async def _walk_all_keys(
    db: AsyncSession,
    *,
    q: str | None,
    limit: int = _WALK_LIMIT,
) -> list[str]:
    repo = StorageHealthRepository(db)
    keys: list[str] = []
    offset = 0
    total: int | None = None
    while True:
        page = await repo.paginate_keys(offset=offset, limit=limit, q=q)
        assert len(page.keys) <= limit
        if total is None:
            total = page.total
        keys.extend(format_key(k.media_type, k.file_id) for k in page.keys)
        span = len(page.keys)
        if span == 0 or offset + span >= total:
            break
        offset += span
    return keys


def test_g2_corpus_matching_parity(run_async: Callable, db: AsyncSession) -> None:
    run_async(seed_corpus(db))
    repo = StorageHealthRepository(db)
    for case in _CORPUS["matching_cases"]:
        if not isinstance(case.get("q"), str):
            continue
        target = case["selected_target"]
        if target.get("outcome") == "reject_422":
            continue
        expected = target["match_keys"]
        got = run_async(_walk_all_keys(db, q=case["q"], limit=100))
        assert got == expected, case["id"]
        # Order check on first page when filtered
        if expected:
            page = run_async(
                repo.paginate_keys(offset=0, limit=min(100, len(expected)), q=case["q"])
            )
            ordered = [format_key(k.media_type, k.file_id) for k in page.keys]
            assert ordered == expected[: len(ordered)], f"order:{case['id']}"


def test_g3_label_cases(sync_url: str) -> None:
    from sqlalchemy import create_engine

    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            for row in _CORPUS["label_cases"]:
                season_lit = literal(row["season"], type_=Integer)
                episode_lit = literal(row["episode"], type_=Integer)
                stmt = select(func.lower(_episode_label_expr(season_lit, episode_lit)))
                got = conn.execute(stmt).scalar_one()
                assert got == row["lower_for_match"], row
    finally:
        engine.dispose()


def test_g4_page_cases(
    run_async: Callable,
    db: AsyncSession,
    tmp_path: Path,
    make_session: Callable[[], AsyncSession],
) -> None:
    run_async(seed_corpus(db))

    async def _delete_keys(keys: list[str]) -> None:
        session = make_session()
        try:
            for kind, fid in (_parse_storage_key(k) for k in keys):
                if kind == "show":
                    await session.execute(
                        delete(EpisodeFile).where(EpisodeFile.id == fid)
                    )
                else:
                    await session.execute(delete(MovieFile).where(MovieFile.id == fid))
            await session.commit()
        finally:
            await session.close()

    for case in _CORPUS["page_cases"]:
        req = case["request"]
        drop = case.get("dropped_during_hydration") or []
        target = case["selected_target"]
        inner = StorageHealthRepository(db)
        repo: StorageHealthRepository = inner
        if drop:
            repo = _DropAfterPaginateRepository(  # type: ignore[assignment]
                inner,
                drop_keys=drop,
                delete_keys=_delete_keys,
            )
        svc = _storage_service(db, tmp_path, repository=repo)
        page = run_async(
            svc.list_files(
                offset=req.get("offset", 0),
                limit=req.get("limit", 50),
                q=req.get("q"),
                state=req.get("state"),
                media_type=req.get("media_type"),
            )
        )
        assert page.total == target["total"], case["id"]
        assert page.next_offset == target["next_offset"], case["id"]
        assert _item_keys(page) == target["hydrated_keys"], case["id"]
        if not drop:
            keys, total = run_async(
                _selected_keys(
                    db,
                    q=req.get("q"),
                    offset=req.get("offset", 0),
                    limit=req.get("limit", 50),
                    state=req.get("state"),
                    media_type=req.get("media_type"),
                )
            )
            assert keys == target["selected_keys"], case["id"]
            assert total == target["total"], case["id"]


@pytest.mark.parametrize("size", _WALK_SIZES)
def test_g4_walk_no_gaps_or_duplicates(
    run_async: Callable, db: AsyncSession, size: int
) -> None:
    run_async(seed_generated(db, size))
    expected = expected_generated_walk_keys(size, q="title")
    keys = run_async(_walk_all_keys(db, q="title", limit=_WALK_LIMIT))
    assert keys == expected
    assert len(keys) == len(set(keys))


def test_g4_concurrent_paginate_shape(
    run_async: Callable,
    db: AsyncSession,
    make_session: Callable[[], AsyncSession],
) -> None:
    run_async(seed_generated(db, 200))
    q = "title"
    limit = 50
    toggle_file = uuid.uuid5(uuid.NAMESPACE_DNS, "691-gen-file:6")

    async def _movie_for_toggle() -> uuid.UUID:
        row = await db.get(MovieFile, toggle_file)
        assert row is not None
        return row.movie_id

    movie_id = run_async(_movie_for_toggle())

    async def _reader() -> None:
        repo = StorageHealthRepository(db)
        for _ in range(200):
            offset = random.randint(0, 500)  # noqa: S311
            page = await repo.paginate_keys(offset=offset, limit=limit, q=q)
            expected_len = min(limit, max(0, page.total - offset))
            assert len(page.keys) == expected_len
            assert len({format_key(k.media_type, k.file_id) for k in page.keys}) == len(
                page.keys
            )

    async def _writer() -> None:
        session = make_session()
        present = True
        try:
            for _ in range(200):
                if present:
                    await session.execute(
                        text("DELETE FROM movie_file WHERE id = :id"),
                        {"id": toggle_file},
                    )
                    present = False
                else:
                    session.add(
                        MovieFile(
                            id=toggle_file,
                            movie_id=movie_id,
                            torrent_id=SYNTHETIC_TORRENT_ID,
                            quality=Quality.hd,
                            variant="",
                            extra="concurrent",
                            import_status=ImportOutcome.imported,
                            sha1="c" * 40,
                        )
                    )
                    present = True
                await session.commit()
        finally:
            await session.close()

    async def _run_both() -> None:
        await asyncio.gather(_reader(), _writer())

    run_async(_run_both())
