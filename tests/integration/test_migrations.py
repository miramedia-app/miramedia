"""Migration smoke and PostgreSQL JSONB semantics."""

from __future__ import annotations

import os
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from miramedia.imports.models import ScanResultCache
from tests.integration._db_url import alembic_sync_url
from tests.integration.builders import seed_pending_scan_row
from tests.pg_disposable import (
    DisposableDatabaseRejectedError,
    database_name_from_url,
    validate_disposable_database_name,
)

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BASE_REVISION = "3ae9e0afdc49"


def _script_directory() -> ScriptDirectory:
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "alembic"))
    return ScriptDirectory.from_config(cfg)


def _repo_head_revision() -> str:
    heads = _script_directory().get_heads()
    assert len(heads) == 1
    return heads[0]


def _immediate_predecessor_revision(head: str) -> str:
    revision = _script_directory().get_revision(head)
    predecessor = revision.down_revision
    if predecessor is None:
        msg = f"head revision {head} has no predecessor to downgrade to"
        raise AssertionError(msg)
    if isinstance(predecessor, tuple):
        msg = (
            f"head revision {head} has multiple predecessors {predecessor}; "
            "cannot select a single immediate predecessor"
        )
        raise TypeError(msg)
    return predecessor


def _assert_disposable_database_for_alembic_downgrade(sync_url: str) -> None:
    """Refuse destructive Alembic commands unless the URL is a disposable test DB."""
    validate_disposable_database_name(database_name_from_url(sync_url))


def _sanitize_database_url(url: str) -> str:
    return make_url(url).render_as_string(hide_password=True)


def _alembic_subprocess_env(
    sync_url: str, *, config_file: str | None = None
) -> dict[str, str]:
    env = {**os.environ, "DATABASE_URL": sync_url}
    if config_file is not None:
        env["MIRAMEDIA_CONFIG_FILE"] = config_file
    return env


def _format_alembic_failure(
    proc: subprocess.CompletedProcess[str], sync_url: str
) -> str:
    safe_url = _sanitize_database_url(sync_url)
    return (
        f"alembic command failed (database={safe_url})\n"
        f"stdout:\n{proc.stdout}\n"
        f"stderr:\n{proc.stderr}"
    )


def _run_alembic(
    sync_url: str, *args: str, config_file: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["uv", "run", "--python", "3.13", "alembic", *args],
        check=False,
        capture_output=True,
        text=True,
        env=_alembic_subprocess_env(sync_url, config_file=config_file),
    )


def _restore_head_revision(sync_url: str) -> subprocess.CompletedProcess[str]:
    _assert_disposable_database_for_alembic_downgrade(sync_url)
    return _run_alembic(sync_url, "upgrade", "head")


def _database_revision(sync_url: str) -> str:
    engine = create_engine(sync_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
            assert row is not None
            return str(row[0])
    finally:
        engine.dispose()


def _plant_unrelated_sentinel(sync_url: str) -> None:
    engine = create_engine(sync_url, pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS plan246_unrelated_sentinel (
                        id integer PRIMARY KEY
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO plan246_unrelated_sentinel (id) VALUES (1) "
                    "ON CONFLICT DO NOTHING"
                )
            )
    finally:
        engine.dispose()


def _sentinel_row_count(sync_url: str) -> int:
    engine = create_engine(sync_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT COUNT(*) FROM plan246_unrelated_sentinel")
            ).first()
            assert row is not None
            return int(row[0])
    finally:
        engine.dispose()


def _drop_unrelated_sentinel(sync_url: str) -> None:
    engine = create_engine(sync_url, pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS plan246_unrelated_sentinel"))
    finally:
        engine.dispose()


def test_repository_head_is_singular() -> None:
    head = _repo_head_revision()
    assert head.strip()


def test_database_revision_matches_repository_head(integration_db_url: str) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    assert _database_revision(sync_url) == _repo_head_revision()


def test_alembic_upgrade_head_is_idempotent(integration_db_url: str) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    proc = _run_alembic(sync_url, "upgrade", "head")
    assert proc.returncode == 0, _format_alembic_failure(proc, sync_url)
    assert _database_revision(sync_url) == _repo_head_revision()


def test_disposable_database_guard_rejects_application_database() -> None:
    with pytest.raises(DisposableDatabaseRejectedError, match="miramedia"):
        _assert_disposable_database_for_alembic_downgrade(
            "postgresql+psycopg://miramedia:secret@127.0.0.1:5433/miramedia"
        )


@pytest.mark.parametrize("run_index", [1, 2], ids=["first-run", "second-run"])
def test_alembic_reversible_traversal_head_to_immediate_predecessor(
    integration_db_url: str, run_index: int
) -> None:
    del run_index
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)

    head = _repo_head_revision()
    predecessor = _immediate_predecessor_revision(head)
    restore_error: str | None = None

    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor

        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == head
    finally:
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = (
                f"failed to restore head revision {head} "
                f"(database={_sanitize_database_url(sync_url)}, "
                f"actual={_database_revision(sync_url)!r})"
            )

    if restore_error is not None:
        pytest.fail(restore_error)


def test_alembic_downgrade_to_base_floor_then_refuses_below(
    integration_db_url: str,
) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)

    head = _repo_head_revision()
    restore_error: str | None = None

    try:
        to_floor = _run_alembic(sync_url, "downgrade", _BASE_REVISION)
        assert to_floor.returncode == 0, _format_alembic_failure(to_floor, sync_url)
        assert _database_revision(sync_url) == _BASE_REVISION

        _plant_unrelated_sentinel(sync_url)

        below_floor = _run_alembic(sync_url, "downgrade", "base")
        assert below_floor.returncode != 0, (
            "expected downgrade below base to fail; "
            f"stdout:\n{below_floor.stdout}\nstderr:\n{below_floor.stderr}"
        )
        assert "Refusing to downgrade below the base migration revision" in (
            below_floor.stderr + below_floor.stdout
        )
        assert _database_revision(sync_url) == _BASE_REVISION
        assert _sentinel_row_count(sync_url) == 1

        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == head
    finally:
        _drop_unrelated_sentinel(sync_url)
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = (
                f"failed to restore head revision {head} "
                f"(database={_sanitize_database_url(sync_url)}, "
                f"actual={_database_revision(sync_url)!r})"
            )

    if restore_error is not None:
        pytest.fail(restore_error)


async def _jsonb_round_trip(db) -> None:
    directory = f"/integration/jsonb/{uuid.uuid4()}"
    await seed_pending_scan_row(
        db,
        directory=directory,
        status="failed",
        extra_payload={"import_error": "boom", "nullable": None},
    )
    row = (
        await db.execute(
            select(ScanResultCache).where(ScanResultCache.directory == directory)
        )
    ).scalar_one()
    assert row.payload["status"] == "failed"
    assert row.payload["import_error"] == "boom"
    assert row.payload["nullable"] is None

    await db.execute(
        text(
            """
            UPDATE scan_result_cache
            SET payload = payload || jsonb_build_object(
                'status', 'queued',
                'claim_token', CAST(:token AS text)
            )
            WHERE directory = :directory
            """
        ),
        {"directory": directory, "token": str(uuid.uuid4())},
    )
    await db.commit()

    refreshed = (
        await db.execute(
            select(ScanResultCache.payload).where(
                ScanResultCache.directory == directory
            )
        )
    ).scalar_one()
    assert refreshed["status"] == "queued"
    assert "claim_token" in refreshed
    assert refreshed["import_error"] == "boom"


def test_jsonb_payload_round_trip_and_nullable_keys(db, run_async) -> None:
    run_async(_jsonb_round_trip(db))


_WATCHLIST_REVISION = "l0a1b2c3d4e5"


def test_upgrade_and_downgrade_traverse_new_watchlist_revision(
    integration_db_url: str,
) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)

    head = _repo_head_revision()
    watchlist_revision = _script_directory().get_revision(_WATCHLIST_REVISION)
    assert watchlist_revision is not None, f"missing revision {_WATCHLIST_REVISION}"
    predecessor = _immediate_predecessor_revision(_WATCHLIST_REVISION)
    assert predecessor == "k9f0a1b2c3d4"
    restore_error: str | None = None

    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        text(
                            """
                            SELECT tablename
                            FROM pg_tables
                            WHERE schemaname = 'public'
                              AND tablename IN (
                                'media_watch_state',
                                'watchlist',
                                'watchlist_item'
                              )
                            """
                        )
                    )
                }
            assert tables == set()
        finally:
            engine.dispose()

        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == head
    finally:
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = (
                f"failed to restore head revision {head} "
                f"(database={_sanitize_database_url(sync_url)}, "
                f"actual={_database_revision(sync_url)!r})"
            )

    if restore_error is not None:
        pytest.fail(restore_error)


_VIEWING_SYNC_CURSOR_REVISION = "s7t8u9v0w1x2"

# The seeded legacy cursor row (see the INSERT below). The column is
# timestamptz, so the driver returns a tz-aware datetime, not the literal.
_LEGACY_CURSOR_TS = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)
_USER_B_MAX_TS = "2026-03-01 08:00:00+00:00"


def _write_viewing_sync_user_map_config(path: Path) -> None:
    path.write_text(
        """
[viewing_sync.jellyfin]
user_map = { "user-a" = "00000000-0000-0000-0000-000000000001", "user-b" = "00000000-0000-0000-0000-000000000002" }
""".lstrip(),
        encoding="utf-8",
    )


def test_upgrade_and_downgrade_traverse_per_user_viewing_sync_cursor_revision(
    integration_db_url: str, tmp_path: Path
) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)

    head = _repo_head_revision()
    cursor_revision = _script_directory().get_revision(_VIEWING_SYNC_CURSOR_REVISION)
    assert cursor_revision is not None, (
        f"missing revision {_VIEWING_SYNC_CURSOR_REVISION}"
    )
    predecessor = _immediate_predecessor_revision(_VIEWING_SYNC_CURSOR_REVISION)
    assert predecessor == "r6s7t8u9v0w1"
    config_file = str(tmp_path / "viewing_sync_user_map.toml")
    _write_viewing_sync_user_map_config(Path(config_file))
    restore_error: str | None = None

    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO viewing_sync_cursor (
                            connector, min_last_played_date, updated_at
                        )
                        VALUES (
                            'jellyfin',
                            '2026-01-15T12:00:00+00:00',
                            now()
                        )
                        ON CONFLICT (connector) DO UPDATE
                        SET min_last_played_date = EXCLUDED.min_last_played_date
                        """
                    )
                )
        finally:
            engine.dispose()

        # A later revision deletes the cursors, so stop at the revision under test.
        upgrade = _run_alembic(
            sync_url, "upgrade", _VIEWING_SYNC_CURSOR_REVISION, config_file=config_file
        )
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == _VIEWING_SYNC_CURSOR_REVISION

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                columns = {
                    row[0]
                    for row in conn.execute(
                        text(
                            """
                            SELECT column_name
                            FROM information_schema.columns
                            WHERE table_schema = 'public'
                              AND table_name = 'viewing_sync_cursor'
                            """
                        )
                    )
                }
                pk_columns = [
                    row[0]
                    for row in conn.execute(
                        text(
                            """
                            SELECT a.attname
                            FROM pg_index i
                            JOIN pg_attribute a
                              ON a.attrelid = i.indrelid
                             AND a.attnum = ANY(i.indkey)
                            JOIN pg_class c ON c.oid = i.indrelid
                            JOIN pg_namespace n ON n.oid = c.relnamespace
                            WHERE n.nspname = 'public'
                              AND c.relname = 'viewing_sync_cursor'
                              AND i.indisprimary
                            ORDER BY array_position(i.indkey, a.attnum)
                            """
                        )
                    )
                ]
                copied_rows = conn.execute(
                    text(
                        """
                        SELECT connector_user_id, min_last_played_date
                        FROM viewing_sync_cursor
                        WHERE connector = 'jellyfin'
                        ORDER BY connector_user_id
                        """
                    )
                ).all()
            assert columns == {
                "connector",
                "connector_user_id",
                "min_last_played_date",
                "updated_at",
            }
            assert pk_columns == ["connector", "connector_user_id"]
            assert copied_rows == [
                ("user-a", _LEGACY_CURSOR_TS),
                ("user-b", _LEGACY_CURSOR_TS),
            ]
        finally:
            engine.dispose()

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        UPDATE viewing_sync_cursor
                        SET min_last_played_date = '2026-02-01T08:00:00+00:00'
                        WHERE connector = 'jellyfin'
                          AND connector_user_id = 'user-a'
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        UPDATE viewing_sync_cursor
                        SET min_last_played_date = '2026-03-01T08:00:00+00:00'
                        WHERE connector = 'jellyfin'
                          AND connector_user_id = 'user-b'
                        """
                    )
                )
        finally:
            engine.dispose()

        collapse = _run_alembic(sync_url, "downgrade", predecessor)
        assert collapse.returncode == 0, _format_alembic_failure(collapse, sync_url)
        assert _database_revision(sync_url) == predecessor

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                row = conn.execute(
                    text(
                        """
                        SELECT min_last_played_date
                        FROM viewing_sync_cursor
                        WHERE connector = 'jellyfin'
                        """
                    )
                ).first()
                assert row is not None
                assert str(row[0]) == _USER_B_MAX_TS
        finally:
            engine.dispose()

        restore = _run_alembic(sync_url, "upgrade", "head")
        assert restore.returncode == 0, _format_alembic_failure(restore, sync_url)
        assert _database_revision(sync_url) == head
    finally:
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = (
                f"failed to restore head revision {head} "
                f"(database={_sanitize_database_url(sync_url)}, "
                f"actual={_database_revision(sync_url)!r})"
            )

    if restore_error is not None:
        pytest.fail(restore_error)


def test_seerr_unique_migration_dedupes_existing_rows(integration_db_url: str) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)
    predecessor = "s7t8u9v0w1x2"
    target = "t8u9v0w1x2y3"
    head = _repo_head_revision()
    ids = [uuid.uuid4() for _ in range(4)]
    movie_id = uuid.uuid4()
    restore_error: str | None = None
    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("""
                        INSERT INTO movie
                            (id, external_id, metadata_provider, name, overview,
                             library, skipped)
                        VALUES (:id, 'plan521', 'test', 'Plan 521', '', '', false)
                    """),
                    {"id": movie_id},
                )
                rows = (
                    (ids[0], None, datetime(2026, 1, 1, tzinfo=UTC), 404),
                    (ids[1], movie_id, datetime(2026, 1, 3, tzinfo=UTC), 404),
                    (ids[2], movie_id, datetime(2026, 1, 2, tzinfo=UTC), 404),
                    (ids[3], None, datetime(2026, 1, 1, tzinfo=UTC), None),
                )
                for row_id, linked_movie, created_at, seerr_id in rows:
                    conn.execute(
                        text("""
                            INSERT INTO media_request
                                (id, media_type, title, external_id, metadata_provider,
                                 status, movie_id, created_at, updated_at, seerr_request_id)
                            VALUES (:id, 'movie', 'Migration test', 'plan521', 'test',
                                    'downloaded', :movie_id, :created_at, :created_at,
                                    :seerr_id)
                        """),
                        {
                            "id": row_id,
                            "movie_id": linked_movie,
                            "created_at": created_at,
                            "seerr_id": seerr_id,
                        },
                    )
        finally:
            engine.dispose()
        upgrade = _run_alembic(sync_url, "upgrade", target)
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                assert (
                    conn.execute(
                        text(
                            "SELECT id FROM media_request WHERE seerr_request_id = 404"
                        )
                    ).scalar_one()
                    == ids[2]
                )
                assert (
                    conn.execute(
                        text("SELECT count(*) FROM media_request WHERE id = :id"),
                        {"id": ids[3]},
                    ).scalar_one()
                    == 1
                )
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(
                            text("""
                            INSERT INTO media_request
                                (id, media_type, title, external_id, metadata_provider,
                                 status, seerr_request_id)
                            VALUES (:id, 'movie', 'Duplicate', 'plan521-duplicate',
                                    'test', 'downloaded', 404)
                        """),
                            {"id": uuid.uuid4()},
                        )
        finally:
            engine.dispose()
        restore = _run_alembic(sync_url, "upgrade", "head")
        assert restore.returncode == 0, _format_alembic_failure(restore, sync_url)
    finally:
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                for row_id in ids:
                    conn.execute(
                        text("DELETE FROM media_request WHERE id = :id"),
                        {"id": row_id},
                    )
                conn.execute(text("DELETE FROM movie WHERE id = :id"), {"id": movie_id})
        finally:
            engine.dispose()
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = f"failed to restore head revision {head}"
    if restore_error is not None:
        pytest.fail(restore_error)


_INDEXER_MIRRORS_REVISION = "v0w1x2y3z4a5"
_SOURCE_INFO_HASH_REVISION = "u9v0w1x2y3z4"


def test_indexer_mirrors_migration_backfills_populated_sites(
    integration_db_url: str,
) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)
    head = _repo_head_revision()
    predecessor = _immediate_predecessor_revision(_INDEXER_MIRRORS_REVISION)
    assert predecessor == _SOURCE_INFO_HASH_REVISION
    ids = [uuid.uuid4() for _ in range(3)]
    restore_error: str | None = None
    expected_seeded = [
        {"url": url, "enabled": True, "source": "seeded"}
        for url in ("https://a.example", "https://b.example")
    ]
    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor

        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                required = {
                    row[0]
                    for row in conn.execute(
                        text("""
                            SELECT column_name
                            FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'indexer_site'
                              AND is_nullable = 'NO' AND column_default IS NULL
                        """)
                    )
                }
                supplied = {
                    "id",
                    "name",
                    "site_type",
                    "url",
                    "available_urls",
                    "api_key",
                    "supports_tv",
                    "supports_movies",
                    "categories_tv",
                    "categories_movies",
                    "cloudflare_protected",
                    "enabled",
                    "is_preloaded",
                }
                assert required <= supplied
                rows = (
                    (ids[0], "seeded", ["https://a.example", "https://b.example"]),
                    (ids[1], "user", ["https://c.example"]),
                    (ids[2], "empty", []),
                )
                for site_id, kind, urls in rows:
                    conn.execute(
                        text("""
                            INSERT INTO indexer_site (
                                id, name, site_type, url, available_urls, api_key,
                                supports_tv, supports_movies, categories_tv,
                                categories_movies, cloudflare_protected, enabled,
                                is_preloaded
                            ) VALUES (
                                :id, :name, 'torznab', 'https://site.example',
                                CAST(:urls AS varchar[]), '', true, true, '5000', '2000',
                                false, true, :preloaded
                            )
                        """),
                        {
                            "id": site_id,
                            "name": f"plan560-{site_id}",
                            "urls": urls,
                            "preloaded": kind == "seeded",
                        },
                    )
        finally:
            engine.dispose()

        upgrade = _run_alembic(sync_url, "upgrade", _INDEXER_MIRRORS_REVISION)
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == _INDEXER_MIRRORS_REVISION
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                mirrors = {
                    row[0]: row[1]
                    for row in conn.execute(
                        text(
                            "SELECT id, mirrors FROM indexer_site WHERE id = ANY(:ids)"
                        ),
                        {"ids": ids},
                    )
                }
                urls = conn.execute(
                    text("SELECT available_urls FROM indexer_site WHERE id = :id"),
                    {"id": ids[0]},
                ).scalar_one()
            assert mirrors[ids[0]] == expected_seeded
            assert mirrors[ids[1]] == [
                {"url": "https://c.example", "enabled": True, "source": "user"}
            ]
            assert mirrors[ids[2]] == []
            assert urls == ["https://a.example", "https://b.example"]
        finally:
            engine.dispose()

        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                rows_left = conn.execute(
                    text("SELECT count(*) FROM indexer_site WHERE id = ANY(:ids)"),
                    {"ids": ids},
                ).scalar_one()
                columns = {
                    row[0]
                    for row in conn.execute(
                        text("""
                            SELECT column_name FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'indexer_site'
                        """)
                    )
                }
            assert rows_left == 3
            assert "mirrors" not in columns
        finally:
            engine.dispose()
        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                assert (
                    conn.execute(
                        text("SELECT mirrors FROM indexer_site WHERE id = :id"),
                        {"id": ids[0]},
                    ).scalar_one()
                    == expected_seeded
                )
        finally:
            engine.dispose()
    finally:
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                for site_id in ids:
                    conn.execute(
                        text("DELETE FROM indexer_site WHERE id = :id"),
                        {"id": site_id},
                    )
        finally:
            engine.dispose()
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = f"failed to restore head revision {head}"
    if restore_error is not None:
        pytest.fail(restore_error)


def test_source_info_hash_migration_backfills_populated_files(
    integration_db_url: str,
) -> None:
    sync_url = alembic_sync_url(integration_db_url)
    _assert_disposable_database_for_alembic_downgrade(sync_url)
    head = _repo_head_revision()
    predecessor = "t8u9v0w1x2y3"
    revision = _script_directory().get_revision(_SOURCE_INFO_HASH_REVISION)
    assert revision is not None
    assert _immediate_predecessor_revision(_SOURCE_INFO_HASH_REVISION) == predecessor
    torrent_id, movie_id = uuid.uuid4(), uuid.uuid4()
    linked_file_id, unlinked_file_id = uuid.uuid4(), uuid.uuid4()
    info_hash = "ab" * 20
    restore_error: str | None = None
    try:
        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        assert _database_revision(sync_url) == predecessor
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                required_by_table = {}
                for table in ("torrent", "movie", "movie_file"):
                    required_by_table[table] = {
                        row[0]
                        for row in conn.execute(
                            text("""
                                SELECT column_name
                                FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = :table
                                  AND is_nullable = 'NO' AND column_default IS NULL
                            """),
                            {"table": table},
                        )
                    }
                assert required_by_table["torrent"] <= {
                    "id",
                    "status",
                    "title",
                    "quality",
                    "hash",
                    "usenet",
                }
                assert required_by_table["movie"] <= {
                    "id",
                    "external_id",
                    "metadata_provider",
                    "name",
                    "overview",
                    "library",
                    "skipped",
                }
                assert required_by_table["movie_file"] <= {
                    "id",
                    "movie_id",
                    "quality",
                    "variant",
                    "torrent_id",
                    "import_status",
                    "attempt_count",
                    "codec",
                    "hdr",
                    "source",
                    "extra",
                }
                conn.execute(
                    text("""
                        INSERT INTO torrent (id, status, title, quality, hash, usenet)
                        VALUES (:id, 'finished', 'Plan 560', 'hd', :hash, false)
                    """),
                    {"id": torrent_id, "hash": info_hash},
                )
                conn.execute(
                    text("""
                        INSERT INTO movie
                            (id, external_id, metadata_provider, name, overview,
                             library, skipped)
                        VALUES (:id, 'plan560', 'test', 'Plan 560', '', '', false)
                    """),
                    {"id": movie_id},
                )
                for file_id, variant, linked_torrent in (
                    (linked_file_id, "linked", torrent_id),
                    (unlinked_file_id, "unlinked", None),
                ):
                    conn.execute(
                        text("""
                            INSERT INTO movie_file (
                                id, movie_id, quality, variant, torrent_id,
                                import_status, attempt_count, codec, hdr, source, extra
                            ) VALUES (
                                :id, :movie_id, 'hd', :variant, :torrent_id,
                                'pending', 0, '', false, '', ''
                            )
                        """),
                        {
                            "id": file_id,
                            "movie_id": movie_id,
                            "variant": variant,
                            "torrent_id": linked_torrent,
                        },
                    )
        finally:
            engine.dispose()

        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                values = dict(
                    conn.execute(
                        text(
                            "SELECT id, source_info_hash FROM movie_file WHERE id IN (:linked, :unlinked)"
                        ),
                        {"linked": linked_file_id, "unlinked": unlinked_file_id},
                    ).all()
                )
                indexes = {
                    row[0]
                    for row in conn.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
                        )
                    )
                }
            assert values[linked_file_id] == info_hash
            assert values[unlinked_file_id] is None
            assert "ix_movie_file_source_info_hash" in indexes
            assert "ix_episode_file_source_info_hash" in indexes
        finally:
            engine.dispose()

        downgrade = _run_alembic(sync_url, "downgrade", predecessor)
        assert downgrade.returncode == 0, _format_alembic_failure(downgrade, sync_url)
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                count = conn.execute(
                    text("SELECT count(*) FROM movie_file WHERE id IN (:a, :b)"),
                    {"a": linked_file_id, "b": unlinked_file_id},
                ).scalar_one()
                columns = {
                    row[0]
                    for row in conn.execute(
                        text("""
                            SELECT column_name FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'movie_file'
                        """)
                    )
                }
            assert count == 2
            assert "source_info_hash" not in columns
        finally:
            engine.dispose()
        upgrade = _run_alembic(sync_url, "upgrade", "head")
        assert upgrade.returncode == 0, _format_alembic_failure(upgrade, sync_url)
        assert _database_revision(sync_url) == head
    finally:
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM movie_file WHERE id = :id"),
                    {"id": linked_file_id},
                )
                conn.execute(
                    text("DELETE FROM movie_file WHERE id = :id"),
                    {"id": unlinked_file_id},
                )
                conn.execute(text("DELETE FROM movie WHERE id = :id"), {"id": movie_id})
                conn.execute(
                    text("DELETE FROM torrent WHERE id = :id"), {"id": torrent_id}
                )
        finally:
            engine.dispose()
        restore = _restore_head_revision(sync_url)
        if restore.returncode != 0:
            restore_error = _format_alembic_failure(restore, sync_url)
        elif _database_revision(sync_url) != head:
            restore_error = f"failed to restore head revision {head}"
    if restore_error is not None:
        pytest.fail(restore_error)
