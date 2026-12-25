"""The commands of the guide "Backup and restore", on disposable databases.

They run ``pg_dump`` and ``pg_restore`` inside the database container, as the guide
does. Set ``MIRAMEDIA_TEST_PG_CONTAINER`` to the name or ID of the container.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from miramedia.auth.db import User
from miramedia.auth.passwords import password_hasher
from miramedia.database.revision import expected_alembic_head
from miramedia.indexers.models import IndexerSite
from miramedia.movies.models import Movie
from miramedia.settings.models import SystemConfigOverride
from tests.integration.conftest import _run_alembic_upgrade
from tests.pg_disposable import (
    disposable_database_sync_url,
    validate_disposable_database_name,
)

pytestmark = pytest.mark.integration
CONTAINER = os.environ.get("MIRAMEDIA_TEST_PG_CONTAINER", "")
PASSWORD = "correct horse battery"


def _in_container(
    database: str, command: str, stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    user = make_url(disposable_database_sync_url()).username
    return subprocess.run(  # noqa: S603 -- fixed command, test only
        [
            "docker",
            "exec",
            "-i",
            "-e",
            f"POSTGRES_USER={user}",
            "-e",
            f"POSTGRES_DB={database}",
            CONTAINER,
            "sh",
            "-c",
            command,
        ],
        input=stdin,
        capture_output=True,
        check=False,
    )


# Keep these two commands the same as in web/content/docs/advanced-features/
# backup-and-restore.mdx.
DUMP = 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'
RESTORE = 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction'

CHECKSUM = """
SELECT count(*), coalesce(md5(string_agg(t::text, '|' ORDER BY t::text)), '')
FROM "{table}" t
"""


@pytest.fixture
def databases() -> Iterator[tuple[str, str]]:
    """Two new databases with the names of disposable databases."""
    if not CONTAINER:
        pytest.skip("MIRAMEDIA_TEST_PG_CONTAINER is not set")
    names = tuple(f"recovery_test_{uuid.uuid4().hex[:10]}" for _ in range(2))
    server = create_engine(disposable_database_sync_url(), isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        for name in names:
            validate_disposable_database_name(name)
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    yield names[0], names[1]
    with server.connect() as conn:
        for name in names:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    server.dispose()


def _url(database: str) -> str:
    url = make_url(disposable_database_sync_url()).set(database=database)
    return url.render_as_string(hide_password=False)


def _content(engine: Engine) -> dict[str, tuple[int, str]]:
    """The number of rows and a checksum of each table."""
    found = {}
    with engine.connect() as conn:
        tables = conn.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all()
        for table in tables:
            row = conn.execute(text(CHECKSUM.format(table=table))).one()
            found[table] = (row[0], row[1])
    return found


def _seed(engine: Engine) -> None:
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    email="ada@example.com",
                    hashed_password=password_hasher.hash(PASSWORD),
                    is_superuser=True,
                    is_verified=True,
                    movie_libraries=["Kids"],
                ),
                Movie(
                    id=uuid.uuid4(),
                    external_id="1",
                    metadata_provider="native",
                    name="Der müde Tod",
                    overview="",
                    year=1921,
                    library="Default",
                    genres=["Fantasy"],
                ),
                IndexerSite(
                    id=uuid.uuid4(),
                    name="Archive",
                    url="https://archive.example.org",
                    api_key="not-a-real-key",
                ),
                SystemConfigOverride(
                    id=1, overrides={"misc": {"timezone": "Europe/Berlin"}}
                ),
            ]
        )
        db.commit()


def test_a_restored_database_is_the_same(databases: tuple[str, str]) -> None:
    source, target = databases
    _run_alembic_upgrade(_url(source))
    old, new = create_engine(_url(source)), create_engine(_url(target))
    try:
        _seed(old)
        dump = _in_container(source, DUMP)
        assert dump.returncode == 0, dump.stderr
        restored = _in_container(target, RESTORE, dump.stdout)
        assert restored.returncode == 0, restored.stderr
        content = _content(old)
        assert sum(rows for rows, _ in content.values()) >= 5
        assert _content(new) == content

        # The start of the app migrates: nothing to do for the same version.
        _run_alembic_upgrade(_url(target))
        with Session(new) as db:
            user = db.query(User).one()
            verified, _ = password_hasher.verify_and_update(
                PASSWORD, user.hashed_password
            )
            assert verified
            revision = db.scalar(text("SELECT version_num FROM alembic_version"))
            assert revision == expected_alembic_head()

        # A restore over existing tables stops before it changes a row.
        again = _in_container(target, RESTORE, dump.stdout)
        assert again.returncode != 0
        assert _content(new) == content
    finally:
        old.dispose()
        new.dispose()


def test_the_start_refuses_a_database_of_a_newer_version(
    databases: tuple[str, str],
) -> None:
    source, _ = databases
    _run_alembic_upgrade(_url(source))
    engine = create_engine(_url(source))
    try:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE alembic_version SET version_num = 'f00000000000'")
            )
        before = _content(engine)
        # The command of scripts/startup.sh; a failure there stops the start.
        proc = subprocess.run(
            ["uv", "run", "--python", "3.13", "alembic", "upgrade", "head"],
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "DATABASE_URL": _url(source)},
        )
        assert proc.returncode != 0
        assert "f00000000000" in proc.stderr
        assert _content(engine) == before
    finally:
        engine.dispose()
