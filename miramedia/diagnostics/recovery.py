"""What a backup of this instance needs. The report has no secret values.

MiraMedia makes no backup itself: the guide "Backup and restore" has the
commands, and the media files belong to the operator.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig, config_path
from miramedia.database.revision import expected_alembic_head
from miramedia.diagnostics.schemas import RecoveryComponent, RecoveryReport
from miramedia.settings.validation import SECRET_OVERRIDE_PATHS
from miramedia.version import APP_VERSION


def _components(config: MiraMediaConfig) -> list[RecoveryComponent]:
    misc = config.misc
    media = {
        "Shows": misc.show_directory,
        "Movies": misc.movie_directory,
        **{f"Show library: {item.name}": item.path for item in misc.show_libraries},
        **{f"Movie library: {item.name}": item.path for item in misc.movie_libraries},
    }
    return [
        RecoveryComponent(
            name="Database",
            path=f"{config.database.host}/{config.database.dbname}",
            need="required",
        ),
        RecoveryComponent(name="Configuration", path=str(config_path), need="required"),
        *(
            RecoveryComponent(name=name, path=str(path), need="own_backup")
            for name, path in media.items()
        ),
        RecoveryComponent(
            name="Downloads that are not finished",
            path=str(misc.torrent_directory),
            need="optional",
        ),
        RecoveryComponent(
            name="Pictures", path=str(misc.image_directory), need="optional"
        ),
    ]


def _secrets_in_use(config: MiraMediaConfig) -> list[str]:
    """The names of the settings that hold a credential, never the values."""
    names = []
    for path in SECRET_OVERRIDE_PATHS | {("auth", "token_secret")}:
        value: object = config
        for part in path:
            value = getattr(value, part, None)
        if value:
            names.append(".".join(path))
    return sorted(names)


async def get_recovery_report(db: AsyncSession) -> RecoveryReport:
    config = MiraMediaConfig()
    return RecoveryReport(
        generated_at=datetime.now(UTC),
        app_version=APP_VERSION,
        database_revision=await db.scalar(
            text("SELECT version_num FROM alembic_version")
        ),
        app_revision=expected_alembic_head(),
        components=_components(config),
        secrets=_secrets_in_use(config),
    )
