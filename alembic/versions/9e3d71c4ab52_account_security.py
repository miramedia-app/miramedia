"""Harden accounts: unique email without case, revoked sessions, no provider tokens.

Revision ID: 9e3d71c4ab52
Revises: f5a6b7c8d9e0
Create Date: 2026-12-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9e3d71c4ab52"
down_revision: str | None = "f5a6b7c8d9e0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _refuse_duplicate_emails() -> None:
    """Stop before any change: only an administrator knows which account to keep."""
    rows = op.get_bind().execute(
        sa.text(
            """
            SELECT email FROM "user"
            WHERE lower(email) IN (
                SELECT lower(email) FROM "user" GROUP BY lower(email) HAVING count(*) > 1
            )
            ORDER BY lower(email), email
            """
        )
    )
    emails = [row.email for row in rows]
    if emails:
        msg = (
            "These accounts have the same email address in different case: "
            f"{', '.join(emails)}. Start the previous version of MiraMedia. "
            "Delete the extra accounts, or change their address, in System > Users. "
            "Then start this version again. No data was changed."
        )
        raise RuntimeError(msg)


def upgrade() -> None:
    _refuse_duplicate_emails()
    op.create_index(
        "uq_user_email_lower", "user", [sa.text("lower(email)")], unique=True
    )
    op.create_table(
        "revoked_session",
        sa.Column("token_hash", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_revoked_session_expires_at", "revoked_session", ["expires_at"]
    )
    op.drop_column("oauth_account", "access_token")
    op.drop_column("oauth_account", "refresh_token")
    op.drop_column("oauth_account", "expires_at")


def downgrade() -> None:
    op.add_column("oauth_account", sa.Column("expires_at", sa.Integer(), nullable=True))
    op.add_column(
        "oauth_account", sa.Column("refresh_token", sa.String(length=4096), nullable=True)
    )
    # The tokens are gone. The older version replaces the empty value at the next login.
    op.add_column(
        "oauth_account",
        sa.Column(
            "access_token", sa.String(length=4096), nullable=False, server_default=""
        ),
    )
    op.alter_column("oauth_account", "access_token", server_default=None)
    op.drop_index("ix_revoked_session_expires_at", table_name="revoked_session")
    op.drop_table("revoked_session")
    op.drop_index("uq_user_email_lower", table_name="user")
