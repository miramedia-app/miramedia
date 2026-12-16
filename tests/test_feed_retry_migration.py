"""DB-free checks for feed retry scheduling migration and model parity."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from miramedia.feeds.models import FeedSource

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "a7b8c9d0e1f2_feed_retry_schedule.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "feed_retry_schedule", _MIGRATION_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_feed_source_model_includes_next_poll_at() -> None:
    ddl = str(CreateTable(FeedSource.__table__).compile(dialect=postgresql.dialect()))
    assert "next_poll_at" in ddl


def test_migration_revision_chain() -> None:
    migration = _load_migration()
    assert migration.revision == "a7b8c9d0e1f2"
    assert migration.down_revision == "a6b7c8d9e0f1"


def test_migration_upgrade_adds_next_poll_at_only() -> None:
    source = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "next_poll_at" in source
    assert "add_column" in source
    assert "drop_column" in source
    lowered = source.lower()
    assert "delete from" not in lowered
    assert lowered.count("add_column") == 1
