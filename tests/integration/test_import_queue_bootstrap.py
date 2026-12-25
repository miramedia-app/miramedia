"""Import-queue first full build is tracked durably, not inferred from row count."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.imports.queue.refresh import sync_import_queue_item
from miramedia.imports.queue.sync import import_queue_is_bootstrapped
from miramedia.imports.queue.tickets import take_queue_ticket
from miramedia.imports.repository import ImportsRepository
from miramedia.imports.schemas import ImportTab, MediaImportItem, TorrentImportItem
from miramedia.imports.service import ImportsService
from miramedia.torrents.schemas import (
    ImportProgress,
    ImportStatusEntry,
    MediaType,
    TorrentId,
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

_REVISION = "f4a5b6c7d8e9"
_PREDECESSOR = "e2f3a4b5c6d7"


@pytest.fixture(scope="session")
def integration_db_url() -> str:
    """Stricter than the shared fixture: explicit test URL, no opt-out flag.

    Runs before the session engine can migrate or truncate anything.
    """
    raw = os.environ.get("MIRAMEDIA_TEST_DATABASE_URL", "").strip()
    if not raw:
        pytest.fail(
            "import-queue bootstrap tests require MIRAMEDIA_TEST_DATABASE_URL "
            "pointing at a disposable PostgreSQL 17 database"
        )
    try:
        validate_disposable_database_name(database_name_from_url(raw))
    except DisposableDatabaseRejectedError as exc:
        pytest.fail(str(exc))
    url = integration_database_url()
    assert_safe_integration_database(url)
    return url


def _service(db: AsyncSession) -> ImportsService:
    return ImportsService(
        repository=ImportsRepository(db),
        torrent_service=MagicMock(),
        show_service=MagicMock(),
        movie_service=MagicMock(),
    )


def _review_torrent() -> TorrentImportItem:
    entry = ImportStatusEntry(
        torrent_id=TorrentId(uuid.uuid4()),
        torrent_title="Synthetic.Review.Release",
        torrent_status=TorrentStatus.finished,
        progress=ImportProgress(total=2, ambiguous=1, imported=1),
        files=[],
    )
    return TorrentImportItem(id=str(entry.torrent_id), entry=entry)


def _done_media() -> MediaImportItem:
    return MediaImportItem(
        id=str(uuid.uuid4()),
        media_type=MediaType.movie,
        media_name="Synthetic Done",
        imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        progress=ImportProgress(total=1, imported=1),
        files=[],
    )


def test_incremental_rows_do_not_skip_first_full_build(
    run_async: Callable, db: AsyncSession
) -> None:
    run_async(_incremental_rows_do_not_skip_first_full_build(db))


async def _incremental_rows_do_not_skip_first_full_build(db: AsyncSession) -> None:
    service = _service(db)
    review, done = _review_torrent(), _done_media()

    # A queued import completes after the purge, before any full build.
    await sync_import_queue_item(db, service, done, ticket=await take_queue_ticket(db))
    assert await import_queue_is_bootstrapped(db) is False

    collect = AsyncMock(return_value=[review, done])
    with patch.object(ImportsService, "_collect_items", collect):
        page = await service.list_imports(tab=ImportTab.review, offset=0, limit=50)
        counts = await service.get_counts()
        await sync_import_queue_item(
            db, service, done, ticket=await take_queue_ticket(db)
        )

    assert [item.id for item in page.items] == [review.id]
    assert page.total == 1
    assert (counts.review, counts.done) == (1, 1)
    assert collect.await_count == 1
    assert await import_queue_is_bootstrapped(db) is True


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


def _execute(sync_url: str, sql: str) -> int:
    engine = create_engine(sync_url)
    try:
        with engine.begin() as conn:
            return conn.execute(text(sql)).rowcount
    finally:
        engine.dispose()


def _count_markers(sync_url: str) -> int:
    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            return int(
                conn.execute(
                    text("SELECT count(*) FROM import_queue_bootstrap")
                ).scalar_one()
            )
    finally:
        engine.dispose()


def test_upgrade_starts_unbootstrapped(integration_db_url: str) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    try:
        _execute(
            sync_url,
            "INSERT INTO import_queue_bootstrap (id, built_at) "
            "VALUES ('current', now())",
        )
        _alembic(sync_url, "downgrade", _PREDECESSOR)
        _alembic(sync_url, "upgrade", _REVISION)
        assert _count_markers(sync_url) == 0
        with pytest.raises(IntegrityError):
            _execute(
                sync_url,
                "INSERT INTO import_queue_bootstrap (id, built_at) "
                "VALUES ('other', now())",
            )
    finally:
        _alembic(sync_url, "upgrade", "head")
