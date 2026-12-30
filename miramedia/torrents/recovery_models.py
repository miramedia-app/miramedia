"""Durable acquisition boundary. Do not cascade deletion of an uncertain intent."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base


class AcquisitionAttempt(Base):
    __tablename__ = "acquisition_attempt"
    __table_args__ = (
        CheckConstraint(
            "state IN ('prepared', 'dispatched', 'outcome_unknown', 'confirmed', 'rejected', 'expired')",
            name="ck_acquisition_attempt_state",
        ),
        Index("uq_acquisition_attempt_active", "operation_key", unique=True),
        Index("ix_acquisition_attempt_state", "state", "updated_at"),
        Index("ix_acquisition_attempt_media", "media_type", "media_id", "created_at"),
        Index("ix_acquisition_attempt_torrent", "torrent_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # A terminal attempt relinquishes its key. NULLs do not collide in PostgreSQL.
    operation_key: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(24))
    action: Mapped[str] = mapped_column(String(24))
    revision: Mapped[int]
    principal_id: Mapped[UUID | None]  # None is the scheduler policy.
    media_type: Mapped[str] = mapped_column(String(8))
    media_id: Mapped[UUID]
    scope: Mapped[dict] = mapped_column(JSONB)
    client_key: Mapped[str] = mapped_column(String(96))
    result_id: Mapped[UUID | None]
    # Manual reviews can precede result persistence. Only pin the result
    # while a client might have it, and keep the audit ID after resolution.
    pending_result_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("indexer_query_result.id", ondelete="RESTRICT"), index=True
    )
    source_site_id: Mapped[UUID | None]
    source_revision: Mapped[str] = mapped_column(String(64))
    payload_key: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[str | None] = mapped_column(String(255))
    torrent_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
