"""Track indexer health, public observations and uncertain acquisitions.

Revision ID: bd9c2b8d691a
Revises: c4e7a19d5b62
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "bd9c2b8d691a"
down_revision: str | None = "c4e7a19d5b62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "indexer_site",
        sa.Column("config_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("indexer_query_result", sa.Column("source_site_id", sa.Uuid()))
    op.add_column(
        "indexer_query_result", sa.Column("source_config_revision", sa.Integer())
    )
    op.create_foreign_key(
        "fk_indexer_result_source",
        "indexer_query_result",
        "indexer_site",
        ["source_site_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_indexer_query_result_source_site_id",
        "indexer_query_result",
        ["source_site_id"],
    )
    op.create_table(
        "indexer_site_health",
        sa.Column(
            "site_id",
            sa.Uuid(),
            sa.ForeignKey("indexer_site.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("operation", sa.String(10), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("issued", sa.BigInteger(), nullable=False),
        sa.Column("completed", sa.BigInteger(), nullable=False),
        sa.Column("leases", postgresql.JSONB(), nullable=False),
        sa.Column("probe_owner", sa.Uuid()),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("last_reason", sa.String(30)),
        sa.Column("next_allowed_at", sa.DateTime(timezone=True)),
        sa.Column("rate_limited_until", sa.DateTime(timezone=True)),
        sa.Column("last_valid_at", sa.DateTime(timezone=True)),
        sa.Column("last_empty_at", sa.DateTime(timezone=True)),
        sa.Column("last_test_success_at", sa.DateTime(timezone=True)),
        sa.Column("first_failure_at", sa.DateTime(timezone=True)),
        sa.Column("previous_reason", sa.String(30)),
        sa.Column("recovered_at", sa.DateTime(timezone=True)),
        sa.Column("mismatch_count", sa.Integer(), nullable=False),
        sa.Column("report", postgresql.JSONB()),
        sa.Column("baseline", postgresql.JSONB()),
    )
    op.create_table(
        "indexer_origin_limit",
        sa.Column("origin_key", sa.String(64), primary_key=True),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_indexer_origin_limit_until", "indexer_origin_limit", ["until"])
    _create_catalog()
    _create_attempts()


def downgrade() -> None:
    _drop_attempts()
    _drop_catalog()
    op.drop_table("indexer_origin_limit")
    op.drop_table("indexer_site_health")
    op.drop_index(
        "ix_indexer_query_result_source_site_id", table_name="indexer_query_result"
    )
    op.drop_constraint(
        "fk_indexer_result_source", "indexer_query_result", type_="foreignkey"
    )
    op.drop_column("indexer_query_result", "source_config_revision")
    op.drop_column("indexer_query_result", "source_site_id")
    op.drop_column("indexer_site", "config_revision")


def _create_catalog() -> None:
    budget = op.create_table(
        "release_catalog_budget",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default="false"),
        sa.CheckConstraint("id = 1", name="ck_release_catalog_singleton"),
    )
    op.bulk_insert(budget, [{"id": 1}])
    op.create_table(
        "release_observation",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "site_id",
            sa.Uuid(),
            sa.ForeignKey("indexer_site.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_config_revision", sa.Integer(), nullable=False),
        sa.Column("info_hash", sa.String(40), nullable=False),
        sa.Column("media_type", sa.String(5), nullable=False),
        sa.Column("media_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("seeders", sa.Integer()),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("quality", sa.String(16), nullable=False),
        sa.Column("season", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("episode", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("id_matched", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("payload_evidence", postgresql.JSONB()),
        sa.Column("evidence_stage", sa.String(16)),
        sa.Column("evidence_at", sa.DateTime(timezone=True)),
        sa.Column("rules_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_review_at", sa.DateTime(timezone=True)),
        sa.Column("lease_owner", sa.String(64)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint(
            "site_id",
            "info_hash",
            "media_type",
            "media_id",
            name="uq_release_observation_scope",
        ),
        sa.CheckConstraint(
            "media_type IN ('movie', 'show')", name="ck_release_observation_type"
        ),
    )
    op.create_index(
        "ix_release_observation_media",
        "release_observation",
        ["media_type", "media_id", "last_seen"],
    )
    op.create_index("ix_release_observation_hash", "release_observation", ["info_hash"])
    op.create_index(
        "ix_release_observation_expiry", "release_observation", ["last_seen"]
    )


def _drop_catalog() -> None:
    op.drop_table("release_observation")
    op.drop_table("release_catalog_budget")


def _create_attempts() -> None:
    op.create_table(
        "acquisition_attempt",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("operation_key", sa.String(100)),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("principal_id", sa.Uuid()),
        sa.Column("media_type", sa.String(8), nullable=False),
        sa.Column("media_id", sa.Uuid(), nullable=False),
        sa.Column("scope", postgresql.JSONB(), nullable=False),
        sa.Column("client_key", sa.String(96), nullable=False),
        sa.Column("result_id", sa.Uuid()),
        sa.Column(
            "pending_result_id",
            sa.Uuid(),
            sa.ForeignKey("indexer_query_result.id", ondelete="RESTRICT"),
        ),
        sa.Column("source_site_id", sa.Uuid()),
        sa.Column("source_revision", sa.String(64), nullable=False),
        sa.Column("payload_key", sa.String(64), nullable=False),
        sa.Column("job_id", sa.String(255)),
        sa.Column("torrent_id", sa.Uuid()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('prepared', 'dispatched', 'outcome_unknown', 'confirmed', 'rejected', 'expired')",
            name="ck_acquisition_attempt_state",
        ),
    )
    op.create_index(
        "uq_acquisition_attempt_active",
        "acquisition_attempt",
        ["operation_key"],
        unique=True,
    )
    op.create_index(
        "ix_acquisition_attempt_state", "acquisition_attempt", ["state", "updated_at"]
    )
    op.create_index(
        "ix_acquisition_attempt_media",
        "acquisition_attempt",
        ["media_type", "media_id", "created_at"],
    )
    op.create_index(
        "ix_acquisition_attempt_pending_result_id",
        "acquisition_attempt",
        ["pending_result_id"],
    )
    op.create_index(
        "ix_acquisition_attempt_torrent", "acquisition_attempt", ["torrent_id"]
    )


def _drop_attempts() -> None:
    # Never drop duplicate protection while delivery could still be unknown.
    op.execute("LOCK TABLE acquisition_attempt IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM acquisition_attempt
                     WHERE state IN ('dispatched','outcome_unknown')) THEN
            RAISE EXCEPTION 'Resolve pending acquisition attempts before downgrade';
          END IF;
        END $$;
    """)
    op.drop_table("acquisition_attempt")
