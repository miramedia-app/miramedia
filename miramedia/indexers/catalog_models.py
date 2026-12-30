"""Scoped evidence for public releases. Download addresses stay in the short-lived result."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base


class ReleaseCatalogBudget(Base):
    """One transaction lock and pause flag shared by API and feed workers."""

    __tablename__ = "release_catalog_budget"
    __table_args__ = (CheckConstraint("id = 1", name="ck_release_catalog_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    paused: Mapped[bool] = mapped_column(server_default="false")


class ReleaseObservation(Base):
    __tablename__ = "release_observation"
    __table_args__ = (
        UniqueConstraint(
            "site_id",
            "info_hash",
            "media_type",
            "media_id",
            name="uq_release_observation_scope",
        ),
        CheckConstraint(
            "media_type IN ('movie', 'show')", name="ck_release_observation_type"
        ),
        Index("ix_release_observation_media", "media_type", "media_id", "last_seen"),
        Index("ix_release_observation_hash", "info_hash"),
        Index("ix_release_observation_expiry", "last_seen"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    site_id: Mapped[UUID] = mapped_column(
        ForeignKey("indexer_site.id", ondelete="CASCADE")
    )
    source_config_revision: Mapped[int]
    info_hash: Mapped[str] = mapped_column(String(40))
    media_type: Mapped[str] = mapped_column(String(5))
    media_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(512))
    size: Mapped[int] = mapped_column(BigInteger)
    seeders: Mapped[int | None]
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality: Mapped[str] = mapped_column(String(16))
    season: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    episode: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    id_matched: Mapped[bool] = mapped_column(server_default="false")
    payload_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    evidence_stage: Mapped[str | None] = mapped_column(String(16))
    evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rules_version: Mapped[int] = mapped_column(server_default="0")
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(server_default="0")
