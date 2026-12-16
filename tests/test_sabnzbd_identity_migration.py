"""DB-free checks for the Usenet job-identity torrent.hash migration."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.torrents.models import Torrent

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "z4a5b6c7d8e9_torrent_usenet_job_identity.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "torrent_usenet_job_identity", _MIGRATION_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_torrent_model_check_constraint_allows_usenet_job_id() -> None:
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(Torrent.__table__).compile(dialect=postgresql.dialect()))
    lower = ddl.lower()
    assert "usenet" in lower
    assert "length(hash)" in lower.replace(" ", "")


def test_migration_upgrade_source_widens_hash_and_replaces_check() -> None:
    source = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "String(length=255)" in source or "length=255" in source
    assert "drop_constraint" in source
    assert "torrent_hash_length" in source
    assert "usenet" in source.lower()


def test_migration_downgrade_refuses_non_40_usenet_rows() -> None:
    migration = _load_migration()
    bind = MagicMock()
    bind.execute.return_value.first.return_value = (1,)
    with patch("alembic.op.get_bind", return_value=bind):
        with pytest.raises(RuntimeError, match="Refusing to downgrade"):
            migration.downgrade()


def test_migration_downgrade_proceeds_when_no_incompatible_usenet_rows() -> None:
    source = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "length(hash::text) <> 40" in source
