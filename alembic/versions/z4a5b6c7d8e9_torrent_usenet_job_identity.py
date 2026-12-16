"""Allow variable-length SABnzbd job ids in torrent.hash.

BitTorrent rows keep the 40-character info-hash rule; Usenet rows require a
non-empty opaque client job id (SABnzbd ``nzo_id``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "z4a5b6c7d8e9"
down_revision: str | None = "y3z4a5b6c7d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("torrent_hash_length", "torrent", type_="check")
    op.alter_column(
        "torrent",
        "hash",
        existing_type=sa.String(length=40),
        type_=sa.String(length=255),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "torrent_hash_length",
        "torrent",
        "(usenet AND length(hash::text) > 0) OR (NOT usenet AND length(hash::text) = 40)",
    )


def downgrade() -> None:
    bind = op.get_bind()
    incompatible = bind.execute(
        sa.text(
            """
            SELECT 1 FROM torrent
            WHERE usenet AND length(hash::text) <> 40
            LIMIT 1
            """
        )
    ).first()
    if incompatible is not None:
        msg = (
            "Refusing to downgrade: Usenet torrent rows with non-40-character "
            "client job identities exist"
        )
        raise RuntimeError(msg)

    op.drop_constraint("torrent_hash_length", "torrent", type_="check")
    op.alter_column(
        "torrent",
        "hash",
        existing_type=sa.String(length=255),
        type_=sa.String(length=40),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "torrent_hash_length",
        "torrent",
        "length(hash::text) = 40",
    )
