"""Unit tests for encode preview HTTP projection and schema guards."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from miramedia.encode import preview_repository as repo
from miramedia.encode.models import EncodePreviewRun
from miramedia.encode.preview_schemas import EncodePreviewCreate, EncodePreviewHeader
from miramedia.encode.preview_service import (
    EncodePreviewService,
    _header_from_row,
    _terminal,
)


def _row(**overrides: object) -> EncodePreviewRun:
    now = datetime.now(UTC)
    base = {
        "id": uuid.uuid4(),
        "owner_user_id": uuid.uuid4(),
        "kind": None,
        "limit_files": 10,
        "time_budget_seconds": 60.0,
        "created_at": now,
        "queued_at": now,
        "wrapper_status": "queued",
        "counts": {},
        "caveats": [],
        "processed_count": 0,
        "truncated": False,
        "counts_complete": False,
    }
    base.update(overrides)
    return EncodePreviewRun(**base)  # type: ignore[arg-type]


def test_create_schema_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        EncodePreviewCreate.model_validate({"limit_files": 5, "extra": True})


def test_header_projection_cancel_states() -> None:
    active = _row(wrapper_status="running", cancel_requested=True)
    header = _header_from_row(active)
    assert header.cancel_state == "acknowledged"
    assert header.terminal is False

    done = _row(
        wrapper_status=None,
        engine_status="completed",
        cancel_requested=True,
        counts_complete=True,
    )
    assert _header_from_row(done).cancel_state == "too_late"
    assert _terminal(done) is True

    lost = _row(
        wrapper_status="failed",
        failure_reason="owner_lost_during_cancel",
        cancel_requested=True,
    )
    assert _header_from_row(lost).cancel_state == "lost"

    cancelled = _row(
        wrapper_status=None,
        engine_status="cancelled",
        cancel_requested=True,
        counts_complete=True,
    )
    assert _header_from_row(cancelled).cancel_state == "terminal"


def test_header_schema_forbids_internal_fields() -> None:
    row = _row(
        wrapper_status=None,
        engine_status="completed",
        counts_complete=True,
        policy_snapshot={
            "target_video_codec": "h264",
            "target_audio_codec": "aac",
            "target_container": "mkv",
            "max_height": 0,
            "reencode_hdr": False,
            "max_concurrent": 1,
            "window_start": "00:00",
            "window_end": "23:59",
            "scan_interval_hours": 6,
            "replace_only_if_smaller": True,
            "crf": 18,
            "preset": "fast",
        },
    )
    header = _header_from_row(row)
    payload = header.model_dump()
    assert "claim_token" not in payload
    EncodePreviewHeader.model_validate(payload)


@pytest.mark.anyio
async def test_create_raises_when_no_report_can_expire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted: list[object] = []

    async def count_rows(_db: object) -> int:
        return 20

    async def evict(_db: object) -> bool:
        return False

    async def lock(_db: object) -> None:
        return None

    monkeypatch.setattr(repo, "_count_retained_rows", count_rows)
    monkeypatch.setattr(repo, "_evict_one_for_cap", evict)
    monkeypatch.setattr(repo, "_acquire_retention_lock", lock)

    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.rollback = AsyncMock()
    db.delete = MagicMock(side_effect=lambda row: deleted.append(row))

    with pytest.raises(repo.PreviewConflictError, match="storage is full"):
        await repo.create_preview(
            db,
            owner_user_id=uuid.uuid4(),
            kind=None,
            limit_files=10,
            time_budget_seconds=60.0,
        )

    assert deleted == []
    db.add.assert_not_called()


@pytest.mark.anyio
async def test_request_cancel_conflict_when_row_already_terminal() -> None:
    owner = uuid.uuid4()
    preview_id = uuid.uuid4()
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=preview_id)
    db.execute = AsyncMock(return_value=MagicMock(rowcount=0))
    db.get = AsyncMock()

    with pytest.raises(repo.PreviewConflictError, match="no longer active"):
        await repo.request_cancel(db, preview_id, owner)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error",
    [
        DBAPIError("stmt", {}, Exception("down")),
        ConnectionRefusedError(),
        PoolTimeoutError(),
    ],
)
async def test_get_header_maps_db_failure_to_store_unavailable(
    error: Exception,
) -> None:
    db = AsyncMock()
    db.get = AsyncMock(side_effect=error)
    service = EncodePreviewService(db)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await service.get_header(uuid.uuid4(), uuid.uuid4())

    assert exc.value.status_code == 503
