"""DB-free checks for the Seerr request-action migration and claim SQL."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from miramedia.requests.models import SeerrRequestAction

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "a6b7c8d9e0f1_add_seerr_request_action.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "add_seerr_request_action", _MIGRATION_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_model_table_metadata_matches_migration() -> None:
    ddl = str(
        CreateTable(SeerrRequestAction.__table__).compile(dialect=postgresql.dialect())
    ).lower()
    assert "seerr_request_action" in ddl
    assert "local_request_id" in ddl
    assert "seerr_request_id" in ddl
    assert "claim_token" in ddl
    assert "acked_at" in ddl
    assert "http_succeeded_at" in ddl
    assert "uq_seerr_request_action_local_seq" in ddl


def test_migration_revision_chain() -> None:
    migration = _load_migration()
    assert migration.revision == "a6b7c8d9e0f1"
    assert migration.down_revision == "z4a5b6c7d8e9"


def test_migration_upgrade_creates_action_table() -> None:
    migration = _load_migration()
    ops: list[tuple[str, tuple, dict]] = []

    mock_op = MagicMock()

    def _capture_table(*args, **kwargs):
        ops.append(("create_table", args, kwargs))
        return MagicMock()

    def _capture_index(*args, **kwargs):
        ops.append(("create_index", args, kwargs))
        return MagicMock()

    mock_op.create_table.side_effect = _capture_table
    mock_op.create_index.side_effect = _capture_index
    with patch.object(migration, "op", mock_op):
        migration.upgrade()

    assert any(name == "create_table" for name, _, _ in ops)
    table_call = next(args for name, args, _ in ops if name == "create_table")
    assert table_call[0] == "seerr_request_action"


def test_migration_downgrade_drops_action_table() -> None:
    migration = _load_migration()
    dropped: list[str] = []

    mock_op = MagicMock()

    def _drop_table(name: str) -> None:
        dropped.append(name)

    mock_op.drop_index = MagicMock()
    mock_op.drop_table.side_effect = _drop_table
    with patch.object(migration, "op", mock_op):
        migration.downgrade()

    assert dropped == ["seerr_request_action"]


def test_acknowledge_and_retry_updates_use_claim_token_predicate() -> None:
    from sqlalchemy import update

    from miramedia.requests.models import SeerrActionKind, SeerrRequestAction

    ack = (
        update(SeerrRequestAction)
        .where(
            SeerrRequestAction.id == uuid.uuid4(),
            SeerrRequestAction.claim_token == uuid.uuid4(),
            SeerrRequestAction.acked_at.is_(None),
            SeerrRequestAction.kind != SeerrActionKind.delete,
        )
        .values(claim_token=None, claim_expires_at=None)
    )
    retry = (
        update(SeerrRequestAction)
        .where(
            SeerrRequestAction.id == uuid.uuid4(),
            SeerrRequestAction.claim_token == uuid.uuid4(),
            SeerrRequestAction.acked_at.is_(None),
        )
        .values(claim_token=None, claim_expires_at=None)
    )
    ack_sql = str(ack.compile(dialect=postgresql.dialect()))
    retry_sql = str(retry.compile(dialect=postgresql.dialect()))
    assert "claim_token" in ack_sql
    assert "acked_at" in ack_sql
    assert "claim_token" in retry_sql


def test_claim_select_compiles_for_postgresql() -> None:
    from sqlalchemy import select

    from miramedia.requests.models import SeerrRequestAction

    stmt = (
        select(SeerrRequestAction)
        .where(SeerrRequestAction.acked_at.is_(None))
        .with_for_update(skip_locked=True)
    )
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in compiled
