from logging.config import fileConfig

from sqlalchemy import (
    engine_from_config,
    pool,
    text,
)

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata

from miramedia.auth.api_tokens import UserApiToken  # noqa: E402, F401
from miramedia.auth.calendar_tokens import CalendarFeedToken  # noqa: E402, F401
from miramedia.auth.db import (  # noqa: E402
    OAuthAccount,
    RevokedSession,  # noqa: F401
    User,
    UserSession,  # noqa: F401
)
from miramedia.auth.second_factor import UserSecondFactor  # noqa: E402, F401
from miramedia.auth.startup_migrations import AuthStartupMigration  # noqa: E402, F401
from miramedia.database import Base  # noqa: E402
from miramedia.encode.models import (  # noqa: E402
    EncodeJob,
    EncodePreviewItem,
    EncodePreviewRun,
    EncodeQueueState,
)
from miramedia.feeds.models import FeedItem, FeedSource  # noqa: E402, F401
from miramedia.imports.models import (  # noqa: E402, F401
    IgnoredImportPath,
    ImportBatch,
    ImportQueueBootstrap,
    ImportQueueItem,
    ImportQueueWrite,
    ScanResultCache,
    ScanRun,
)
from miramedia.indexers.catalog_models import ReleaseCatalogBudget, ReleaseObservation  # noqa: E402, F401
from miramedia.indexers.models import (  # noqa: E402, F401
    IndexerOriginLimit,
    IndexerQueryResult,
    IndexerSite,
    IndexerSiteHealth,
)
from miramedia.logs.models import ActivityLog  # noqa: E402
from miramedia.media_inventory import MediaFileInventory  # noqa: E402
from miramedia.movies.models import Movie, MovieFile  # noqa: E402
from miramedia.notifications.delivery_health import (  # noqa: E402, F401
    NotificationDeliveryHealth,
)
from miramedia.notifications.models import (  # noqa: E402, F401
    Notification,
    NotificationMute,
    NotificationReceipt,
)
from miramedia.playback.models import MediaWatchState, PlaybackProgress  # noqa: E402
from miramedia.prune.models import PruneRun  # noqa: E402, F401
from miramedia.requests.models import MediaRequest, SeerrRequestAction  # noqa: E402, F401
from miramedia.saved_views.models import SavedView  # noqa: E402, F401
from miramedia.scheduler_worker_health import SchedulerWorkerHealth  # noqa: E402, F401
from miramedia.settings.models import SystemConfigOverride  # noqa: E402, F401
from miramedia.shows.models import (  # noqa: E402
    Episode,
    EpisodeFile,
    Season,
    Show,
)
from miramedia.subtitles.arr_ids import ArrIdMap  # noqa: E402, F401
from miramedia.torrents.models import (  # noqa: E402, F401
    ManualParseToken,
    Torrent,
    TorrentBlock,
    TorrentHistory,
)
from miramedia.torrents.recovery_models import AcquisitionAttempt  # noqa: E402, F401
from miramedia.viewing_sync.models import (  # noqa: E402, F401
    ViewingSyncCursor,
    ViewingSyncProposal,
    ViewingSyncQuarantine,
    ViewingSyncRun,
)
from miramedia.viewing_sync.trakt.accounts import TraktAccount  # noqa: E402, F401
from miramedia.watchlists.models import Watchlist, WatchlistItem  # noqa: E402

target_metadata = Base.metadata

# this is to keep pycharm from complaining about/optimizing unused imports
# noinspection PyStatementEffect
__all__ = [
    "ActivityLog",
    "EncodeJob",
    "EncodePreviewItem",
    "EncodePreviewRun",
    "EncodeQueueState",
    "Episode",
    "EpisodeFile",
    "ImportBatch",
    "IndexerQueryResult",
    "MediaFileInventory",
    "MediaWatchState",
    "Movie",
    "MovieFile",
    "Notification",
    "OAuthAccount",
    "PlaybackProgress",
    "ScanResultCache",
    "ScanRun",
    "Season",
    "Show",
    "Torrent",
    "User",
    "Watchlist",
    "WatchlistItem",
]


# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


from miramedia.database.migration_url import (  # noqa: E402
    migration_url_for_alembic_config,
)

config.set_main_option("sqlalchemy.url", migration_url_for_alembic_config())


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    def include_object(
        _object: object | None,
        name: str | None,
        type_: str | None,
        _reflected: bool | None,
        _compare_to: object | None,
    ) -> bool:
        return not (type_ == "table" and name == "apscheduler_jobs")

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )

        with context.begin_transaction():
            # The compose files stop a statement after 60 seconds. A migration of a
            # large table can take longer, and it would fail at each start again.
            connection.execute(text("SET LOCAL statement_timeout = 0"))
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
