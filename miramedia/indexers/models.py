from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.sqltypes import BigInteger

from miramedia.database import Base
from miramedia.torrents.schemas import Quality


class IndexerQueryResult(Base):
    __tablename__ = "indexer_query_result"
    __table_args__ = (
        Index("ix_indexer_query_result_created_at", "created_at"),
        # The order of the search results.
        Index(
            "idx_indexer_query_result_score_seeders",
            text("score DESC"),
            text("seeders DESC NULLS LAST"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str]
    download_url: Mapped[str]
    seeders: Mapped[int | None] = mapped_column(Integer, nullable=True)
    flags = mapped_column(ARRAY(String))
    quality: Mapped[Quality]
    season = mapped_column(ARRAY(Integer))
    episode = mapped_column(ARRAY(Integer))
    size = mapped_column(BigInteger)
    usenet: Mapped[bool]
    age: Mapped[int | None]  # days
    score: Mapped[int] = mapped_column(default=0)
    indexer: Mapped[str | None]
    source_site_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("indexer_site.id", ondelete="SET NULL"), index=True
    )
    # On site deletion the FK clears, but this still identifies a revoked result.
    source_config_revision: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IndexerSite(Base):
    __tablename__ = "indexer_site"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    config_revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    site_type: Mapped[str] = mapped_column(String(20), default="torznab")
    url: Mapped[str]
    # Derived, backward-compat view: the enabled mirror URLs in order. Kept in
    # sync from ``mirrors`` on every write; consumed by the live search, the
    # connectivity probe, and older clients.
    available_urls: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    # Source of truth for the mirror list: an ordered list of
    # ``{"url", "enabled", "source"}`` dicts. ``source`` is "seeded" (code-
    # shipped, undeletable) or "user" (deletable). See indexers/mirror_state.py.
    mirrors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    api_key: Mapped[str] = mapped_column(default="")
    supports_tv: Mapped[bool] = mapped_column(default=True)
    supports_movies: Mapped[bool] = mapped_column(default=True)
    categories_tv: Mapped[str] = mapped_column(default="5000")
    categories_movies: Mapped[str] = mapped_column(default="2000")
    cloudflare_protected: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    is_preloaded: Mapped[bool] = mapped_column(default=False)
    # Lower priority searches first when results are merged. Default 100 keeps existing
    # rows ordered by name (no behavioural change until users start re-ranking).
    priority: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IndexerSiteHealth(Base):
    """At most two rows per configured site. Only the lease owner can finish."""

    __tablename__ = "indexer_site_health"
    site_id: Mapped[UUID] = mapped_column(
        ForeignKey("indexer_site.id", ondelete="CASCADE"), primary_key=True
    )
    operation: Mapped[str] = mapped_column(String(10), primary_key=True)
    revision: Mapped[int]
    issued: Mapped[int] = mapped_column(BigInteger, default=0)
    completed: Mapped[int] = mapped_column(BigInteger, default=0)
    leases: Mapped[dict[str, float]] = mapped_column(JSONB, default=dict)
    probe_owner: Mapped[UUID | None]
    consecutive_failures: Mapped[int] = mapped_column(default=0)
    last_reason: Mapped[str | None] = mapped_column(String(30))
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rate_limited_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_valid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_empty_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    first_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_reason: Mapped[str | None] = mapped_column(String(30))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mismatch_count: Mapped[int] = mapped_column(default=0)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    baseline: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class IndexerOriginLimit(Base):
    """A provider's delay applies across endpoints, credentials and operations."""

    __tablename__ = "indexer_origin_limit"
    origin_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
