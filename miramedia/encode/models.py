from __future__ import annotations

import uuid
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base


class EncodeJob(Base):
    __tablename__ = "encode_job"
    __table_args__ = (
        CheckConstraint("kind IN ('movie', 'episode')", name="ck_encode_job_kind"),
        CheckConstraint(
            "status IN ('pending','running','completed','failed','cancelled')",
            name="ck_encode_job_status",
        ),
        Index(
            "uq_encode_job_active_file",
            "kind",
            "file_id",
            unique=True,
            postgresql_where=text("status IN ('pending','running')"),
        ),
        Index("ix_encode_job_status_created", "status", "created_at"),
        Index("ix_encode_job_file", "kind", "file_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16))
    file_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    executor: Mapped[str] = mapped_column(
        String(32), default="native", server_default="native"
    )
    external_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    policy_snapshot: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    working_path: Mapped[str | None] = mapped_column(String, nullable=True)
    source_path: Mapped[str | None] = mapped_column(String, nullable=True)
    progress_pct: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    speed: Mapped[str | None] = mapped_column(String, nullable=True)
    eta_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_size_bytes: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default="0"
    )
    # With source_size_bytes: the file that the last attempt read.
    source_mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    claim_token: Mapped[UUID | None] = mapped_column(nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class EncodeQueueState(Base):
    __tablename__ = "encode_queue_state"
    __table_args__ = (
        CheckConstraint("id = 'current'", name="ck_encode_queue_state_current"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default="current")
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


_PREVIEW_STATUS_PAIR = (
    "(wrapper_status = 'queued' AND engine_status IS NULL) OR "
    "(wrapper_status = 'running' AND engine_status IS NULL) OR "
    "(wrapper_status = 'failed' AND engine_status IS NULL) OR "
    "(wrapper_status IS NULL AND engine_status IN ('completed', 'cancelled')) OR "
    "(wrapper_status = 'expired' AND engine_status IS NULL) OR "
    "(wrapper_status = 'expired' AND engine_status IN ('completed', 'cancelled'))"
)


class EncodePreviewRun(Base):
    __tablename__ = "encode_preview_run"
    __table_args__ = (
        CheckConstraint(
            "wrapper_status IS NULL OR wrapper_status IN "
            "('queued','running','failed','expired')",
            name="ck_encode_preview_run_wrapper_status",
        ),
        CheckConstraint(
            "engine_status IS NULL OR engine_status IN ('completed','cancelled')",
            name="ck_encode_preview_run_engine_status",
        ),
        CheckConstraint(
            _PREVIEW_STATUS_PAIR,
            name="ck_encode_preview_run_status_pair",
        ),
        CheckConstraint(
            "kind IS NULL OR kind IN ('movie', 'episode')",
            name="ck_encode_preview_run_kind",
        ),
        CheckConstraint(
            "truncation_reason IS NULL OR truncation_reason IN ('file_cap', 'time_cap')",
            name="ck_encode_preview_run_truncation",
        ),
        CheckConstraint(
            "failure_reason IS NULL OR failure_reason IN "
            "('worker_error','restart_exhausted','owner_lost_during_cancel','not_claimed')",
            name="ck_encode_preview_run_failure_reason",
        ),
        CheckConstraint(
            "limit_files >= 1 AND limit_files <= 2000",
            name="ck_encode_preview_run_limit_files",
        ),
        CheckConstraint(
            "time_budget_seconds > 0 AND time_budget_seconds <= 1800",
            name="ck_encode_preview_run_time_budget",
        ),
        CheckConstraint("processed_count >= 0", name="ck_encode_preview_run_processed"),
        CheckConstraint("restart_count >= 0", name="ck_encode_preview_run_restart"),
        CheckConstraint(
            "schema_version = 1", name="ck_encode_preview_run_schema_version"
        ),
        Index(
            "uq_encode_preview_run_global_active",
            text("(1)"),
            unique=True,
            postgresql_where=text("wrapper_status IN ('queued', 'running')"),
        ),
        Index(
            "uq_encode_preview_run_owner_active",
            "owner_user_id",
            unique=True,
            postgresql_where=text("wrapper_status IN ('queued', 'running')"),
        ),
        Index(
            "ix_encode_preview_run_owner_created",
            "owner_user_id",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    limit_files: Mapped[int] = mapped_column(Integer)
    time_budget_seconds: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retain_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    not_before: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    restart_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wrapper_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    engine_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    policy_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    cancel_acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claim_token: Mapped[UUID | None] = mapped_column(nullable=True)
    claim_owner: Mapped[UUID | None] = mapped_column(nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    counts: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    counts_complete: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    truncated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    truncation_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    caveats: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    failure_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failure_class: Mapped[str | None] = mapped_column(String(128), nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class EncodePreviewItem(Base):
    __tablename__ = "encode_preview_item"
    __table_args__ = (
        Index(
            "uq_encode_preview_item_run_ordinal",
            "run_id",
            "ordinal",
            unique=True,
        ),
        Index("ix_encode_preview_item_run_ordinal", "run_id", "ordinal"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("encode_preview_run.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
