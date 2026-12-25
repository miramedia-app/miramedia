"""Integration guard: ORM metadata matches Alembic head after upgrade."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from alembic import command
from miramedia.auth.api_tokens import UserApiToken  # noqa: F401
from miramedia.auth.db import (  # noqa: F401
    OAuthAccount,
    RevokedSession,
    User,
    UserSession,
)
from miramedia.auth.second_factor import UserSecondFactor  # noqa: F401
from miramedia.auth.startup_migrations import AuthStartupMigration  # noqa: F401
from miramedia.database import Base
from miramedia.encode.models import (  # noqa: F401
    EncodeJob,
    EncodePreviewItem,
    EncodePreviewRun,
    EncodeQueueState,
)
from miramedia.feeds.models import FeedItem, FeedSource  # noqa: F401
from miramedia.imports.models import (  # noqa: F401
    IgnoredImportPath,
    ImportBatch,
    ImportQueueBootstrap,
    ImportQueueItem,
    ImportQueueWrite,
    ScanResultCache,
    ScanRun,
)
from miramedia.indexers.models import IndexerQueryResult, IndexerSite  # noqa: F401
from miramedia.logs.models import ActivityLog  # noqa: F401
from miramedia.media_inventory import MediaFileInventory  # noqa: F401
from miramedia.movies.models import Movie, MovieFile  # noqa: F401
from miramedia.notifications.delivery_health import (  # noqa: F401
    NotificationDeliveryHealth,
)
from miramedia.notifications.models import (  # noqa: F401
    Notification,
    NotificationMute,
    NotificationReceipt,
)
from miramedia.playback.models import MediaWatchState, PlaybackProgress  # noqa: F401
from miramedia.prune.models import PruneRun  # noqa: F401
from miramedia.requests.models import MediaRequest, SeerrRequestAction  # noqa: F401
from miramedia.scheduler_worker_health import SchedulerWorkerHealth  # noqa: F401
from miramedia.settings.models import SystemConfigOverride  # noqa: F401
from miramedia.shows.models import Episode, EpisodeFile, Season, Show  # noqa: F401
from miramedia.subtitles.arr_ids import ArrIdMap  # noqa: F401
from miramedia.torrents.models import (  # noqa: F401
    ManualParseToken,
    Torrent,
    TorrentBlock,
    TorrentHistory,
)
from miramedia.viewing_sync.models import (  # noqa: F401
    ViewingSyncCursor,
    ViewingSyncProposal,
    ViewingSyncQuarantine,
    ViewingSyncRun,
)
from miramedia.watchlists.models import Watchlist, WatchlistItem  # noqa: F401
from tests.integration._db_url import alembic_sync_url

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config(sync_url: str) -> Config:
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))
    return cfg


def _upgrade_head(sync_url: str) -> None:
    previous_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = sync_url
    try:
        command.upgrade(_alembic_config(sync_url), "head")
    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url


def test_orm_metadata_matches_alembic_head(integration_db_url: str) -> None:
    """Tables, columns, types, indexes, and the presence of defaults are equal.

    Alembic cannot compare each default value, so the test compares only whether
    the database and the model have one.
    """
    sync_url = alembic_sync_url(integration_db_url)
    _upgrade_head(sync_url)
    engine = create_engine(sync_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection=connection, opts={"compare_type": True}
            )
            assert compare_metadata(context, Base.metadata) == []

            inspector = inspect(connection)
            different = []
            for table in Base.metadata.sorted_tables:
                stored = {c["name"]: c for c in inspector.get_columns(table.name)}
                different += [
                    f"{table.name}.{column.name}"
                    for column in table.columns
                    if not (stored[column.name]["default"] or "").startswith("nextval")
                    and (stored[column.name]["default"] is None)
                    != (column.server_default is None)
                ]
            assert different == []
    finally:
        engine.dispose()
