# Data model

| | |
|---|---|
| Status | Shipped. |
| Code | `miramedia/database/`, `alembic/`, `alembic.ini`, `scripts/migration_head_audit.py`, and the model modules that this file names |
| Tables | 48 application tables in the `public` schema |
| Migrations | 48 revisions. The head is `7a2f0c91be64`. |
| Baseline | Version 1.2.0 |

This spec is the reference for database structure: tables, keys, relations, sessions, pools, and migrations. The domain specs describe the behavior that reads and writes the tables.

## Conventions in this file

- Column types are PostgreSQL types. A column can hold NULL only when its type cell says "null".
- "CASCADE" and "SET NULL" are the `ON DELETE` rule of a foreign key.
- "Partial" means that an index has a `WHERE` condition.
- `timestamptz` is `timestamp with time zone`.
- A "soft reference" is a column that holds the ID of another row without a foreign key. The database does not protect it.
- The ORM and the migrations can differ in server defaults and in some indexes. This file describes the migrated database. "Known gaps" lists the differences.

## Persistence stack

### Components

| Component | Choice | Source |
|---|---|---|
| Server | PostgreSQL 17 (`postgres:17-alpine`) | `docker-compose.yaml`, `docker-compose.dev.yaml`, `docker-compose.synology.yaml` |
| ORM | SQLAlchemy with the async API. All models use one `declarative_base()` named `Base`. | `miramedia/database/__init__.py` |
| Application driver | asyncpg (`postgresql+asyncpg`) | `miramedia/database/__init__.py` (`build_db_url`) |
| Synchronous driver | psycopg (`postgresql+psycopg`) for Alembic and the database log handler | `miramedia/database/migration_url.py`, `miramedia/logs/handler.py` |
| Task runtime driver | A plain `postgresql://` URL for DBOS and psycopg (`driver="psycopg_plain"`) | `miramedia/task_runtime.py` (`task_database_url`) |
| Migrations | Alembic, one linear history | `alembic/env.py`, `alembic.ini` |
| Extensions | `pg_stat_statements` and `pg_trgm`. The initial revision creates both. | `alembic/versions/3ae9e0afdc49_initial_schema.py` |

`build_db_url` and `render_db_url` build every URL that comes from `[database]` with `URL.create`. Special characters such as `@` and `%` in a password are escaped the same way for all drivers. A URL from `DATABASE_URL` is used as it is, so the operator must escape it.

### Engines and pools

`init_engine` in `miramedia/database/__init__.py` creates three async engines in each API process and each scheduler process. The process that runs Alembic does not call it. A second call returns the existing request engine.

| Engine | Pool size | Overflow | Checkout timeout | Use |
|---|---|---|---|---|
| `engine` (request pool) | 20 | 20 | 30 s | HTTP requests through `get_session`, media title locks, and the scheduler leadership connection |
| `background_engine` (background pool) | 10 | 10 | 60 s | Scheduled tasks, imports, encode work, and startup database work |
| `healthcheck_engine` | No pool (`NullPool`) | None | Connect timeout 2 s | Health checks. A full request pool or background pool does not block them. |

The request pool and the background pool also use these settings:

- `pool_pre_ping=True`. SQLAlchemy tests a connection at checkout and replaces a dead connection.
- `pool_recycle=240`. SQLAlchemy replaces a connection that is older than 240 seconds at its next checkout. The value is below the server limit of 300 seconds for a session that is idle in a transaction.

Other connections do not use these pools:

| Connection | Limit | Source |
|---|---|---|
| Database log handler, a synchronous engine on its own thread | Pool of 5, no overflow, recycle 1800 s | `miramedia/logs/handler.py` |
| PostgreSQL event bridge (LISTEN and NOTIFY) | One asyncpg connection | `miramedia/events/bus.py` |
| DBOS client and DBOS runtime | Library defaults. MiraMedia sets no pool size. | `miramedia/task_runtime.py` |
| DBOS schema creation | One psycopg connection while it runs | `miramedia/task_runtime.py` (`ensure_task_schema`) |

A deployment with a separate scheduler container has two processes. Each API worker process also has its own set of engines. The server limit `max_connections` must cover the sum.

### Pool metrics

`_wire_pool_observability` attaches SQLAlchemy pool events to Prometheus counters. The label `pool` is `request` or `background`.

| Metric | Type | Meaning |
|---|---|---|
| `miramedia_db_pool_checkout_total` | Counter | Checkouts |
| `miramedia_db_pool_checkin_total` | Counter | Returns |
| `miramedia_db_pool_invalidate_total` | Counter | Connections marked as broken |
| `miramedia_db_pool_connect_total` | Counter | New database connections |
| `miramedia_db_pool_size` | Gauge | Configured size |
| `miramedia_db_pool_checked_out` | Gauge | Connections in use |
| `miramedia_db_pool_overflow` | Gauge | Overflow connections |

`export_pool_gauges` refreshes the gauges. [System](domains/system.md) describes the health, metrics, and diagnostics screens.

### Server limits in the compose files

| PostgreSQL setting | `docker-compose.yaml` | `docker-compose.synology.yaml` | Effect |
|---|---|---|---|
| `max_connections` | 100 | 50 | Total connections |
| `idle_in_transaction_session_timeout` | 300000 ms | 300000 ms | The server closes a session that holds an open transaction without work for 5 minutes. |
| `statement_timeout` | 60000 ms | 60000 ms | The server stops a statement after 1 minute. |
| `lock_timeout` | 10000 ms | 10000 ms | A wait for a lock fails after 10 seconds. |
| `log_min_duration_statement` | 500 ms | 500 ms | The server logs slower statements. |
| `shared_preload_libraries` | `pg_stat_statements` | `pg_stat_statements` | Query statistics for operators |

The Synology file also sets smaller pools: 10 and 5 for requests, 5 and 5 for background work, and 3 for logs.

### Configuration

The section `[database]` in `config.toml` maps to `DbConfig` in `miramedia/database/config.py`. An environment variable with the prefix `MIRAMEDIA_DATABASE__` overrides a key. No other environment variable changes the section. [Configuration](configuration.md) owns the precedence rules.

| Key | Default | Effect |
|---|---|---|
| `[database] host` | `localhost` | Server host. `config.example.toml` sets `db`, the compose service name. |
| `[database] port` | `5432` | Server port |
| `[database] user` | `miramedia` | Role name |
| `[database] password` | `miramedia` | Role password |
| `[database] dbname` | `miramedia` | Database name |

| Environment variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_DB_POOL_SIZE` | 20 | Request pool size |
| `MIRAMEDIA_DB_MAX_OVERFLOW` | 20 | Request pool overflow |
| `MIRAMEDIA_DB_BG_POOL_SIZE` | 10 | Background pool size |
| `MIRAMEDIA_DB_BG_MAX_OVERFLOW` | 10 | Background pool overflow |
| `MIRAMEDIA_DB_POOL_RECYCLE` | 240 | Maximum connection age in seconds for both pools |
| `MIRAMEDIA_LOG_POOL_SIZE` | 5 | Pool of the database log handler |
| `DATABASE_URL` | Not set | Alembic uses it before `[database]`. `init_engine` uses it only when the caller passes no configuration. The API and the scheduler always pass `[database]`. |
| `MIRAMEDIA_TEST_DATABASE_URL` | Not set | Disposable database for the PostgreSQL tests |
| `MIRAMEDIA_TEST_PG_CONTAINER` | Not set | Docker container of that database. The backup and restore test runs `pg_dump` and `pg_restore` in it. The test is skipped without the variable. |

The request pool and the background pool turn off the plan compilation of PostgreSQL (`jit`). On a test library with 20,000 movies and 150,000 episodes, the compilation took 200 ms for each large statement: the filter "Watched" needed 1,450 ms with it and 35 ms without it. The same measurement showed no need for one more index.

If a proxy such as PgBouncer in transaction mode sits in front of PostgreSQL, the code needs a change. asyncpg prepares statements, so the engine must then pass `statement_cache_size` 0. It must also leave out the start parameter `jit`, or the proxy must ignore it. No setting exists for this.

## Sessions and transactions

### Session factories

| Factory | Bound to | Used by |
|---|---|---|
| `SessionLocal` | Request pool | The FastAPI dependency `get_session` (`DbSessionDependency`), API token lookup, and startup admin promotion |
| `SessionLocalBackground` | Background pool | `background_session()`, `miramedia/background_services.py`, and workers that open their own session |

Both factories set `expire_on_commit=False`, `autoflush=False`, and `autocommit=False`. Objects stay readable after a commit. Code must call `flush()` when a later query must see a pending change.

### Request session

1. `get_session` opens one `AsyncSession` for the request.
2. The session takes a connection at the first statement, not before.
3. When the route returns without an exception, the dependency commits and closes the session. The response starts after that.
4. When the route raises `HTTPException`, `RequestValidationError`, or `MiraMediaError`, the dependency rolls back and raises the exception again without a log entry.
5. When the route raises any other exception, the dependency rolls back, logs a traceback, and raises the exception again.

Many repository methods also commit inside the method, for example `TorrentRepository.save_manual_parse_token` in `miramedia/torrents/repository.py`. One request can therefore contain more than one transaction.

### Background session

`background_session()` yields a new session from the background pool. It commits on a clean exit and rolls back on an exception. `miramedia/background_services.py` uses it to build service graphs for tasks.

### No open transaction during slow work

A session must not keep a transaction open across slow external work. Examples are indexer searches, metadata requests, subtitle downloads, torrent client calls, media streams, and disk scans. Code calls `release_session_before_external_io(db)` first:

1. It commits the pending transaction.
2. If the commit fails, it logs the error and rolls back.
3. It closes the session. The connection returns to the pool.
4. The next statement on the same session takes a new connection.

The function logs its own errors and does not raise them. `release_sessions_before_external_io` does the same for several sessions and skips duplicates.

A caller must know that the release commits. Work before the release stays in the database when later work fails.

### Advisory locks

PostgreSQL advisory locks coordinate work between processes. `miramedia/advisory_locks.py` has all keys, and each purpose has one key.

| Key | Type | Purpose | Source |
|---|---|---|---|
| 4871260042 | Session | Scheduler leadership | `miramedia/scheduler_leadership.py` |
| 4871260046 | Transaction | Changes to the import queue tables | `miramedia/imports/queue/tickets.py` |
| 4871260048 | Session | One fulfillment of the requests at a time | `miramedia/scheduler_tasks/media.py` |
| 4871260049 | Session | One sender of new requests to Seerr at a time | `miramedia/requests/repository.py` |
| 4871260043 | Transaction | Promotion of `admin_emails` | `miramedia/auth/startup_migrations.py` |
| 4871260047 | Session | Creation of the `dbos` schema | `miramedia/task_runtime.py` |
| 4871260044 | Transaction | Encode preview retention | `miramedia/encode/preview_repository.py` |
| 4871260045 | Transaction | Creation of the first administrator | `miramedia/auth/db.py` |
| 4871260100 plus the Seerr or local request number modulo 1000000000 | Transaction | Order of outbound Seerr actions | `miramedia/requests/repository.py` |
| A 64-bit BLAKE2b hash of the media kind and ID | Session, on its own autocommit connection from the request pool | Changes to one movie or show | `miramedia/media_mutation_lock.py` |

### The `dbos` schema

The DBOS task runtime keeps queues, jobs, and cron schedules in the schema `dbos` of the same database. Alembic does not manage it. `ensure_task_schema` creates or upgrades it under an advisory lock. It runs in the API startup before the first request, and again when the scheduler leader starts the runtime. The 47 application tables have no foreign key into this schema. [Background jobs](background-jobs.md) owns the runtime and the retention of finished jobs.

### Requirements for sessions

| ID | Requirement |
|---|---|
| REQ-DATA-001 | Each API process and each scheduler process must create one request engine, one background engine, and one health check engine. A repeated `init_engine` call must return the existing request engine. |
| REQ-DATA-002 | The request pool must default to 20 connections, 20 overflow connections, and a 30 second checkout timeout. |
| REQ-DATA-003 | The background pool must default to 10 connections, 10 overflow connections, and a 60 second checkout timeout. |
| REQ-DATA-004 | The health check engine must open a new connection for each check, with a 2 second connect timeout. |
| REQ-DATA-005 | The request pool and the background pool must test a connection before use and must recycle connections after 240 seconds by default. |
| REQ-DATA-006 | A request session must commit after success and roll back after an exception. |
| REQ-DATA-073 | A request session must commit and close before the response starts (`Depends(get_session, scope="function")`). The next request of the client then finds the change. A dependency with `yield` that uses this session must have the same scope. `tests/test_request_session_commit.py` checks each route. |
| REQ-DATA-007 | A request session must log a traceback only for an exception that is not an expected HTTP, validation, or domain error. |
| REQ-DATA-008 | A background session must commit on a clean exit and roll back on an exception. |
| REQ-DATA-009 | `release_session_before_external_io` must commit, close the session, and leave the session usable for the next statement. |
| REQ-DATA-010 | `release_session_before_external_io` must close the connection also when its commit fails. |
| REQ-DATA-011 | `get_session` and `background_session` must raise `RuntimeError` when `init_engine` did not run. |
| REQ-DATA-012 | Database URLs that the code builds from `[database]` must escape credentials with one shared function for all drivers. A URL from `DATABASE_URL` must keep the escaping of the operator. |
| REQ-DATA-013 | The `dbos` schema must exist before the API serves requests, also when the scheduler runs in another container. |

## Table catalog

### All tables by owner

| Owner spec | Tables |
|---|---|
| [Library](domains/library.md) | `show`, `season`, `episode`, `episode_file`, `movie`, `movie_file`, `media_file_inventory` |
| [Downloads](domains/downloads.md) | `torrent`, `torrent_history`, `torrent_block`, `manual_parse_token` |
| [Indexers](domains/indexers.md) | `indexer_site`, `indexer_query_result` |
| [Feeds](domains/feeds.md) | `feed_source`, `feed_item` |
| [Imports](domains/imports.md) | `scan_result_cache`, `scan_run`, `import_batch`, `import_queue_item`, `import_queue_bootstrap`, `import_queue_write`, `ignored_import_path` |
| [Streaming and playback](domains/streaming-and-playback.md) | `playback_progress`, `media_watch_state` |
| [Watchlists](domains/watchlists.md) | `watchlist`, `watchlist_item` |
| [Library](domains/library.md#saved-views) | `saved_view` |
| [Viewing sync](domains/viewing-sync.md) | `viewing_sync_cursor`, `viewing_sync_run`, `viewing_sync_proposal`, `viewing_sync_quarantine`, `trakt_account` |
| [Subtitles](domains/subtitles.md) | `arr_id_map` |
| [Auth](domains/auth.md) | `user`, `oauth_account`, `revoked_session`, `user_session`, `user_second_factor`, `user_api_tokens`, `calendar_feed_tokens`, `auth_startup_migration` |
| [Requests](domains/requests.md) | `media_request`, `seerr_request_action` |
| [Encode](domains/encode.md) | `encode_job`, `encode_queue_state`, `encode_preview_run`, `encode_preview_item` |
| [Prune](domains/prune.md) | `prune_run` |
| [Notifications and events](domains/notifications-and-events.md) | `notification`, `notification_receipt`, `notification_mute`, `notification_delivery_health` |
| [Configuration](configuration.md) | `system_config_override` |
| [System](domains/system.md) | `activity_log` |
| [Background jobs](background-jobs.md) | `scheduler_worker_health` |

The `public` schema also has the Alembic table `alembic_version` and the read-only view `specials_skip_audit`.

### PostgreSQL enum types

| Type | Values | Python enum |
|---|---|---|
| `quality` | `uhd`, `fullhd`, `hd`, `sd`, `unknown` | `Quality` in `miramedia/torrents/schemas.py`. The numbers in Python are 1 to 5 in this order. |
| `torrentstatus` | `finished`, `downloading`, `paused`, `error`, `unknown` | `TorrentStatus` in `miramedia/torrents/schemas.py` |
| `importoutcome` | `pending`, `imported`, `failed_no_match`, `failed_io`, `ambiguous` | `ImportOutcome` in `miramedia/file_status.py` |

Other state columns are text. Some have a check constraint. The table sections say which.

### Singleton tables

These tables hold at most one row. A check constraint fixes the primary key.

| Table | Fixed key | Row creation |
|---|---|---|
| `system_config_override` | `id = 1` | First settings save |
| `scan_run` | `id = 'current'` | Imports code |
| `import_batch` | `id = 'current'` | First queued scan import |
| `import_queue_bootstrap` | `id = 'current'` | First full rebuild of the import queue |
| `encode_queue_state` | `id = 'current'` | Revision `x2y3z4a5b6c7` |

## Library tables

```mermaid
erDiagram
    show ||--o{ season : "CASCADE"
    season ||--o{ episode : "CASCADE"
    episode ||--o{ episode_file : "CASCADE"
    movie ||--o{ movie_file : "CASCADE"
    torrent |o--o{ episode_file : "SET NULL"
    torrent |o--o{ movie_file : "SET NULL"
    episode_file ||..o{ media_file_inventory : "soft file_id"
    movie_file ||..o{ media_file_inventory : "soft file_id"
    show {
        uuid id PK
        varchar external_id UK
        varchar metadata_provider UK
    }
    season {
        uuid id PK
        uuid show_id FK
        int number
    }
    episode {
        uuid id PK
        uuid season_id FK
        int number
    }
    movie {
        uuid id PK
        varchar external_id UK
        varchar metadata_provider UK
    }
```

A dotted line is a soft reference.

### `show`

A TV show in the library.

- Model: `Show` in `miramedia/shows/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: (`external_id`, `metadata_provider`).
- Indexes: `imdb_id`, `skipped`, `list_progress_status`, `last_metadata_check`, (`library`, `name`), a trigram GIN index on `name`, and partial indexes on `auto_download_backoff_until` and `metadata_failure_backoff_until` where the value is not NULL.

| Column | Type | Meaning |
|---|---|---|
| `id` | uuid | Identity |
| `external_id`, `metadata_provider` | varchar | ID at the metadata provider, and the provider name |
| `imdb_id` | varchar, null | IMDb ID |
| `name`, `overview` | varchar | Title and description |
| `year` | integer, null | First year |
| `ended` | boolean | The show has no more planned episodes. |
| `library` | varchar | Library name. An empty string means the default library. |
| `folder_name` | varchar, null | Folder in the library. Null until the first import is on disk |
| `original_language` | varchar, null | Original language |
| `continuous_download` | boolean, null | Override for automatic download of new episodes. NULL uses the global setting. |
| `preferred_quality`, `preferred_codec` | jsonb, null | JSON array of option names. NULL uses the global setting. An empty array means "Any". |
| `subtitle_languages` | jsonb, null | JSON array of language codes. NULL uses the global setting. |
| `skipped` | boolean | The user does not want the show. |
| `prune_exempt` | boolean | Prune must not delete files of the show. |
| `vote_average` | double precision, null | Provider rating |
| `content_rating` | varchar, null | Age rating |
| `genres`, `cast` | jsonb, null | JSON arrays of names |
| `alternative_titles` | jsonb, null | JSON array of titles from the provider |
| `custom_alternative_titles` | jsonb, null | JSON array of titles from the user |
| `last_metadata_check` | timestamptz, null | Last metadata refresh |
| `metadata_failure_backoff_until` | timestamptz, null | Metadata refresh skips the show until this time. |
| `auto_download_backoff_until` | timestamptz, null | Automatic download skips the show until this time. |
| `quality_upgrades` | boolean, null | Override for quality upgrades. NULL uses the global setting. |
| `upgrade_until_quality` | varchar, null | Override for the quality at which upgrades stop |
| `quality_upgrade_checked_at` | timestamptz, null | Time of the last upgrade search. A change of the rule clears it. |
| `wanted_episode_count`, `downloaded_episode_count` | integer | Stored counts for the library list |
| `list_progress_status` | varchar(16) | `none`, `partial`, `complete`, or `skipped`. Derived from the two counts. No check constraint. |

### `season`

A season of a show. Number 0 holds specials.

- Model: `Season` in `miramedia/shows/models.py`.
- Primary key: `id`.
- Foreign keys: `show_id` to `show.id`, CASCADE.
- Unique: (`show_id`, `number`).
- Indexes: `show_id`, `skipped`.

| Column | Type | Meaning |
|---|---|---|
| `show_id` | uuid | Parent show |
| `number` | integer | Season number |
| `skipped` | boolean | The user does not want the season. |

### `episode`

An episode of a season.

- Model: `Episode` in `miramedia/shows/models.py`.
- Primary key: `id`.
- Foreign keys: `season_id` to `season.id`, CASCADE.
- Unique: (`season_id`, `number`).
- Indexes: `season_id`, `skipped`, `downloaded`.

| Column | Type | Meaning |
|---|---|---|
| `season_id` | uuid | Parent season |
| `number` | integer | Episode number in the season |
| `title` | varchar | Title |
| `overview` | varchar, null | Description |
| `skipped` | boolean | The user does not want the episode. |
| `downloaded` | boolean | Stored flag. True when an imported file exists. |
| `air_date` | date, null | Local air date. The scheduler uses this column. |
| `air_time` | time, null | Local air time for display. NULL when the provider gives only a date. |

### `episode_file`

One expected or imported file for one episode.

- Model: `EpisodeFile` in `miramedia/shows/models.py`.
- Primary key: `id`.
- Foreign keys: `episode_id` to `episode.id`, CASCADE. `torrent_id` to `torrent.id`, SET NULL.
- Unique: `uq_episode_file_naming` on (`episode_id`, `quality`, `codec`, `variant`, `extra`). These columns decide the file name on disk.
- Indexes: `episode_id`, `torrent_id`, `source_info_hash`, `import_status`.
- Partial indexes: `import_status` for rows that are not imported, `episode_id` for imported rows without `sha1`, and `import_status` for rows without a torrent in `failed_io` or `failed_no_match`.

| Column | Type | Meaning |
|---|---|---|
| `episode_id` | uuid | Episode |
| `torrent_id` | uuid, null | Live download. NULL after the torrent row is deleted. |
| `source_info_hash` | varchar(40), null | Hash of the source torrent. It stays after the torrent row is deleted. |
| `quality` | `quality` | Resolution class |
| `codec`, `source`, `variant`, `extra` | varchar | Parts of the file name. `variant` comes from the user. `extra` separates two files that would have the same name. The empty string means "not set". |
| `hdr` | boolean | The video is HDR. |
| `import_status` | `importoutcome` | Result of the last import attempt |
| `import_error` | varchar, null | Error text of the last attempt |
| `imported_at`, `last_attempt_at` | timestamptz, null | Time of the import and of the last attempt |
| `attempt_count` | integer | Number of import attempts |
| `sha1` | varchar, null | Checksum for the integrity audit. NULL means "not computed". |
| `missing_since` | timestamptz, null | The disk check that first did not find the file. NULL when the file is there. |

| `import_status` value | Meaning |
|---|---|
| `pending` | No import attempt finished. |
| `imported` | The file is in the library. |
| `failed_no_match` | No source file matched. |
| `failed_io` | A file operation failed. |
| `ambiguous` | The app cannot choose one source file. Several files match, or no video resolves for a movie. |

[Imports](domains/imports.md) owns the transitions and the retry rules.

### `movie`

A movie in the library.

- Model: `Movie` in `miramedia/movies/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: (`external_id`, `metadata_provider`).
- Indexes: `imdb_id`, `skipped`, `downloaded`, (`library`, `name`), a trigram GIN index on `name`, and the same two partial backoff indexes as `show`.

`movie` has the same meaning as `show` for these columns: `external_id`, `metadata_provider`, `imdb_id`, `name`, `overview`, `year`, `library`, `folder_name`, `original_language`, `continuous_download`, `preferred_quality`, `preferred_codec`, `subtitle_languages`, `skipped`, `prune_exempt`, `vote_average`, `content_rating`, `genres`, `cast`, `last_metadata_check`, `metadata_failure_backoff_until`, `auto_download_backoff_until`, `quality_upgrades`, `upgrade_until_quality`, and `quality_upgrade_checked_at`. It has these other columns:

| Column | Type | Meaning |
|---|---|---|
| `release_date` | date, null | Release date |
| `runtime` | integer, null | Runtime from the provider |
| `downloaded` | boolean | Stored flag. True when an imported file exists. |

### `movie_file`

One expected or imported file for one movie.

- Model: `MovieFile` in `miramedia/movies/models.py`.
- Primary key: `id`.
- Foreign keys: `movie_id` to `movie.id`, CASCADE. `torrent_id` to `torrent.id`, SET NULL.
- Unique: `uq_movie_file_naming` on (`movie_id`, `quality`, `codec`, `variant`, `extra`).
- Indexes: the same set as `episode_file`, with `movie_id` in place of `episode_id`.
- Columns: the same as `episode_file`, with `movie_id` in place of `episode_id`.

### `media_file_inventory`

A cache of files that the app already found on disk. Playback and subtitle requests read it to avoid a directory scan. `episode_file` and `movie_file` stay the source of truth for expected files.

- Model: `MediaFileInventory` in `miramedia/media_inventory.py`.
- Primary key: `id`.
- Foreign keys: None. `file_id` is a soft reference to `episode_file.id` or `movie_file.id`.
- Unique: `uq_media_file_inventory_lookup` on (`file_id`, `kind`, `language`), and a unique index on `path`.
- Indexes: None.

| Column | Type | Meaning |
|---|---|---|
| `file_id` | uuid | File row that owns the path |
| `media_type` | varchar | Context for diagnostics. Not part of the key. |
| `kind` | varchar | `video` or `subtitle` |
| `language` | varchar | Subtitle language. Empty for a video. |
| `path` | varchar | Path on disk |
| `size_bytes`, `mtime_ns` | bigint | Values from the last file check |
| `last_seen_at` | timestamptz | Time of the last write |

`find_inventory_path` deletes a row when its file no longer exists. `upsert_inventory_path` moves a row to the new key when the path is already stored under another key.

## Acquisition and import tables

```mermaid
erDiagram
    feed_source ||--o{ feed_item : "CASCADE"
    torrent |o--o{ episode_file : "SET NULL"
    torrent |o--o{ movie_file : "SET NULL"
    torrent |o..o{ torrent_history : "soft torrent_id"
    torrent |o..o{ import_queue_item : "soft ref_id"
    torrent_history |o..o{ import_queue_item : "soft ref_id"
    scan_result_cache |o..o{ import_queue_item : "soft ref_id"
    indexer_site {
        uuid id PK
        jsonb mirrors
    }
    indexer_query_result {
        uuid id PK
        varchar indexer
    }
    torrent {
        uuid id PK
        varchar hash UK
    }
    torrent_history {
        uuid id PK
        varchar info_hash UK
    }
    torrent_block {
        varchar info_hash PK
    }
    manual_parse_token {
        uuid id PK
    }
    scan_run {
        varchar id PK
    }
    import_batch {
        varchar id PK
    }
    import_queue_bootstrap {
        varchar id PK
    }
    import_queue_write {
        varchar kind PK
        varchar ref_id PK
    }
    ignored_import_path {
        uuid id PK
        text path UK
    }
```

### `torrent`

A live download. The row goes away after the import cleanup. Startup deletes rows that no media file uses.

- Model: `Torrent` in `miramedia/torrents/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: `hash`.
- Checks: `torrent_hash_length`. A BitTorrent row needs a hash of 40 characters. A Usenet row needs a value that is not empty.
- Indexes: `status`, a partial index on `status` for rows that are not `finished`, `created_at` descending, and (`created_at`, `id`) descending.

| Column | Type | Meaning |
|---|---|---|
| `status` | `torrentstatus` | Last known client state |
| `title` | varchar | Release name |
| `quality` | `quality` | Resolution class from the title |
| `hash` | varchar(255) | Identity at the download client. An info hash for BitTorrent. The SABnzbd job ID (`nzo_id`) for Usenet. |
| `usenet` | boolean | The row is a Usenet job. |
| `release_key` | varchar(40), null | Block key of a Usenet release, from its title and size. NULL for BitTorrent. |
| `created_at` | timestamptz | Time of the download start |

| `status` value | Meaning |
|---|---|
| `downloading` | The client downloads the data. |
| `finished` | The data is complete and ready for import. |
| `paused` | The client paused the download. |
| `error` | The client reports an error. |
| `unknown` | The client gives no usable state. |

### `torrent_history`

The permanent log of downloads. It has one row per BitTorrent hash. The Done tab of Imports reads it.

- Model: `TorrentHistory` in `miramedia/torrents/models.py`.
- Primary key: `id`.
- Foreign keys: None. `torrent_id` and `media_id` are soft references, so the row survives the torrent and the title.
- Unique: partial index `uq_torrent_history_info_hash` on `info_hash` where it is not NULL.
- Indexes: `outcome`, `imported_at` descending.

| Column | Type | Meaning |
|---|---|---|
| `torrent_id` | uuid, null | Torrent row, while it exists |
| `info_hash` | varchar(40), null | Lowercase info hash. NULL for a Usenet job. |
| `title` | text | Release name |
| `quality` | `quality` | Resolution class |
| `usenet` | boolean | Usenet job |
| `media_type` | varchar, null | `show` or `movie` |
| `media_id`, `media_name`, `media_year` | uuid, text, integer, all null | Copy of the title data at write time |
| `outcome` | varchar | See the state table. No check constraint. |
| `files` | jsonb | JSON array of `ImportFileDetail` objects: `media_label`, `variant`, `quality`, `import_status`, `import_error`, `last_attempt_at`, `imported_at`, `attempt_count` |
| `files_total`, `files_imported` | integer | File counts |
| `import_error` | text, null | Error summary |
| `created_at` | timestamptz | Row creation |
| `imported_at`, `removed_at` | timestamptz, null | Time of the import and of the removal |

| `outcome` value | Meaning |
|---|---|
| `downloaded` | The download started. No import result exists. |
| `imported` | The import succeeded. |
| `failed` | An import attempt did not fully succeed. |
| `removed` | The torrent was removed before a successful import. |

### `torrent_block`

The deny list of releases.

- Model: `TorrentBlock` in `miramedia/torrents/models.py`.
- Primary key: `info_hash`.
- Foreign keys: None.
- Indexes: `ix_blocked_torrent_hash_lower` on `lower(info_hash)`. New rows store lowercase values. Reads compare without case.

| Column | Type | Meaning |
|---|---|---|
| `info_hash` | varchar(40) | Info-hash, or the release key of a Usenet release |
| `title` | text, null | Release name |
| `reason` | text | Reason code, for example `no_video_files`, `no_meaningful_video`, or `user_blocked` |
| `blocked_at` | timestamptz | Time of the block |

### `manual_parse_token`

A short-lived result of the manual torrent parse step. The download step uses each token once.

- Model: `ManualParseToken` in `miramedia/torrents/models.py`.
- Primary key: `id`. The client sends it as the download token.
- Foreign keys: None.
- Indexes: `created_at`.

| Column | Type | Meaning |
|---|---|---|
| `payload` | jsonb | Synthetic release: `id`, `title`, `download_url`, `seeders`, `flags`, `size`, `usenet`, `age`, `score`, `indexer` |
| `created_at` | timestamptz | Creation time. Cleanup deletes rows older than 30 minutes by default. |

### `indexer_site`

A configured native or Torznab indexer.

- Model: `IndexerSite` in `miramedia/indexers/models.py`.
- Primary key: `id`.
- Foreign keys and unique constraints: None.

| Column | Type | Meaning |
|---|---|---|
| `name` | varchar | Site name |
| `site_type` | varchar(20) | `native` or `torznab`. No check constraint. |
| `url` | varchar | Active URL |
| `mirrors` | jsonb | Ordered JSON array of `{"url", "enabled", "source"}`. `source` is `seeded` (from the code, the user cannot delete it) or `user`. This is the source of truth. |
| `available_urls` | varchar[] | Enabled mirror URLs in order. Derived from `mirrors`. |
| `api_key` | varchar | Key for a Torznab site |
| `supports_tv`, `supports_movies` | boolean | Media types |
| `categories_tv`, `categories_movies` | varchar | Category lists for Torznab. New rows default to `5000` and `2000`. |
| `cloudflare_protected` | boolean | The site needs the Cloudflare solver. |
| `enabled` | boolean | The site takes part in searches. |
| `is_preloaded` | boolean | The seeder created the site. |
| `priority` | integer | Lower values come first. Default 100. |
| `last_success_at` | timestamptz, null | Last successful use |
| `last_test_status` | varchar(20), null | `ok` or `error` |
| `last_test_at` | timestamptz, null | Last connectivity test |
| `created_at`, `updated_at` | timestamptz | Row times |

### `indexer_query_result`

A stored search result. A download request refers to its ID, so the client does not receive the download URL.

- Model: `IndexerQueryResult` in `miramedia/indexers/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Indexes: `created_at`, and (`score` descending, `seeders` descending with NULL last).

| Column | Type | Meaning |
|---|---|---|
| `title` | varchar | Release name |
| `download_url` | varchar | Magnet link or torrent URL |
| `seeders` | integer, null | Seeders. NULL means "unknown". |
| `flags` | varchar[], null | Release flags |
| `quality` | `quality` | Resolution class |
| `season`, `episode` | integer[], null | Parsed numbers |
| `size` | bigint, null | Size in bytes |
| `usenet` | boolean | Usenet release |
| `age` | integer, null | Age of the release in days. NULL means "unknown". |
| `score` | integer | Final score |
| `indexer` | varchar, null | Indexer name |
| `created_at` | timestamptz | Creation time. `[misc] indexer_query_result_retention_days` controls deletion. The default is 7. |

### `feed_source`

One polled feed, with its cursor and its lease.

- Model: `FeedSource` in `miramedia/feeds/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: `uq_feed_source_backend_indexer` on (`backend`, `indexer_key`).
- Indexes: `lease_until`.

| Column | Type | Meaning |
|---|---|---|
| `backend` | varchar(32) | `jackett`, `prowlarr`, `torznab`, or `native` |
| `indexer_key` | varchar(128) | Indexer identity at the backend |
| `name` | varchar(255), null | Name of the indexer |
| `protocol` | varchar(16) | `torznab`, `newznab`, or `native` |
| `enabled` | boolean | The poller uses the source. |
| `watermark_pub_date`, `watermark_guid` | timestamptz and varchar(512), null | Cursor of the newest item |
| `lease_owner`, `lease_until` | varchar(64) and timestamptz, null | Poll lease |
| `consecutive_failures` | integer | Failure count for backoff |
| `last_success_at` | timestamptz, null | Last successful poll |
| `next_poll_at` | timestamptz, null | Next allowed poll. NULL means "due now". |
| `last_error` | text, null | Last error |
| `created_at`, `updated_at` | timestamptz | Row times |

### `feed_item`

One observed release and its decision.

- Model: `FeedItem` in `miramedia/feeds/models.py`.
- Primary key: `id`.
- Foreign keys: `source_id` to `feed_source.id`, CASCADE. `bound_media_id` is a soft reference.
- Unique: partial indexes on (`source_id`, `provider_guid`) and on (`source_id`, `info_hash`), each where the second column is not NULL. `uq_feed_item_source_url` on `source_id` and the MD5 value of `download_url_redacted`, for rows without a GUID and an info-hash.
- Indexes: (`source_id`, `first_seen_at`).

| Column | Type | Meaning |
|---|---|---|
| `provider_guid` | varchar(512), null | Item ID in the feed. An ID that is a URL or a magnet link is stored as a fingerprint. |
| `info_hash` | varchar(64), null | Torrent hash |
| `download_url_redacted` | text, null | Scheme, host, and fingerprint of the download URL |
| `title`, `size`, `indexer`, `usenet`, `seeders`, `age` | text, bigint, varchar(128) null, boolean, integer null, integer null | Release data |
| `imdb_id`, `tmdb_id`, `tvdb_id` | varchar(32), null | Provider IDs in the feed |
| `bound_media_type`, `bound_media_id` | varchar(16) and uuid, null | Library title that the release matched |
| `decision` | varchar(32) | `seen`, `unmatched`, `drop_score`, `not_wanted`, `already_have`, `active_download`, `deny_listed`, `would_grab`, `skipped_destination`, or `error`. No check constraint. |
| `score` | integer, null | Score |
| `first_seen_at`, `decided_at` | timestamptz | First observation and last decision |
| `attempt_count` | integer | The code always writes 1. |

### `scan_result_cache`

The result of the last library scan, one row per directory that is not in the library.

- Model: `ScanResultCache` in `miramedia/imports/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: `directory`.
- Indexes: an expression index on `payload->>'status'`.

| Column | Type | Meaning |
|---|---|---|
| `directory` | text | Scanned directory |
| `payload` | jsonb | A `ScanResult` object plus claim keys |
| `scanned_at` | timestamptz | Scan time |

The `ScanResult` keys are `directory`, `detected_name`, `detected_year`, `media_type_hint`, `library_name`, `size_bytes`, `file_count`, `candidates`, `provider_candidates`, `files`, `status`, `imported_name`, `imported_media_id`, `imported_media_type`, and `import_error`. A queued row also has `queued_at`, `claim_token`, and, after the worker starts, `worker_started_at`.

| `payload.status` value | Meaning |
|---|---|
| `pending` | The directory waits for the user or for automatic import. |
| `queued` | A worker owns the row through `claim_token`. |
| `imported` | The import succeeded. |
| `failed` | The import failed. `import_error` has the reason. |

### `scan_run`

The state of the last library scan. Singleton.

- Model: `ScanRun` in `miramedia/imports/models.py`.
- Primary key: `id`, always `current` (`scan_run_singleton`).
- Foreign keys: None.

| Column | Type | Meaning |
|---|---|---|
| `state` | varchar(16) | `idle`, `running`, `done`, or `error`. No check constraint. |
| `started_at`, `finished_at` | timestamptz, null | Scan times |
| `items_found` | integer | Number of results |
| `last_error` | text, null | Error of the last scan |
| `run_token` | uuid, null | The run that owns the row |
| `heartbeat_at` | timestamptz, null | Last sign of life of the worker |

### `import_batch`

The total for the "Importing N/M" progress message. Singleton.

- Model: `ImportBatch` in `miramedia/imports/models.py`.
- Primary key: `id`, always `current` (`import_batch_singleton`).
- Foreign keys: None.
- Column: `total` (integer), the number of scan rows sent to workers in the current batch. The app computes the finished count from the rows that are still `queued`.

### `import_queue_item`

A derived index for the Imports page. It gives SQL paging and search over torrents, scans, and history. A rebuild can recreate every row.

- Model: `ImportQueueItem` in `miramedia/imports/models.py`.
- Primary key: `id`.
- Foreign keys: None. `ref_id` is a soft reference that depends on `kind`.
- Unique: `uq_import_queue_item_ref` on (`kind`, `ref_id`, `tab`).
- Indexes: (`tab`, `bucket_rank`, `sort_at`).

| Column | Type | Meaning |
|---|---|---|
| `kind` | varchar(16) | `torrent`, `scan`, or `media` |
| `ref_id` | text | Torrent ID, scan directory, or `torrent_history` ID |
| `tab` | varchar(16) | `review`, `retry`, `done`, or `all` |
| `bucket_rank` | integer | Order in a tab. 0 is Review, 1 is Retry, 2 is Done. |
| `sort_at` | timestamptz | Sort time |
| `payload` | jsonb | The complete API item for the row. The models are in `miramedia/imports/schemas.py`. |
| `search_fields` | text[] | Two lowercase search values. The column has no default, so each writer must supply it. |

### `import_queue_bootstrap`

A marker that a full rebuild of `import_queue_item` committed. Singleton.

- Model: `ImportQueueBootstrap` in `miramedia/imports/models.py`.
- Primary key: `id`, always `current` (`import_queue_bootstrap_singleton`).
- Foreign keys: None.
- Columns: `built_at` (timestamptz), the time of the last full rebuild, and `ticket` (bigint), its write number.

### `import_queue_write`

The newest write of one queue reference since the last full rebuild.

- Model: `ImportQueueWrite` in `miramedia/imports/models.py`.
- Primary key: (`kind`, `ref_id`).
- Foreign keys: None.
- Column: `ticket` (bigint), a value of the sequence `import_queue_ticket_seq`.

### `ignored_import_path`

A scan path that the user chose to ignore.

- Model: `IgnoredImportPath` in `miramedia/imports/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: `path`.
- Columns: `path` (text) and `created_at` (timestamptz).

## Playback, list, and sync tables

```mermaid
erDiagram
    user ||--o{ playback_progress : "CASCADE"
    movie_file |o--o{ playback_progress : "CASCADE"
    episode_file |o--o{ playback_progress : "CASCADE"
    user ||--o{ media_watch_state : "CASCADE"
    movie |o--o{ media_watch_state : "CASCADE"
    episode |o--o{ media_watch_state : "CASCADE"
    user ||--o{ watchlist : "CASCADE"
    watchlist ||--o{ watchlist_item : "CASCADE"
    movie |o--o{ watchlist_item : "CASCADE"
    show |o--o{ watchlist_item : "CASCADE"
    episode |o--o{ watchlist_item : "CASCADE"
    viewing_sync_run ||--o{ viewing_sync_proposal : "CASCADE"
    viewing_sync_run ||--o{ viewing_sync_quarantine : "CASCADE"
    user |o..o{ viewing_sync_proposal : "soft miramedia_user_id"
    viewing_sync_cursor {
        varchar connector PK
        varchar connector_user_id PK
    }
```

### `playback_progress`

The playback position of one user in one file.

- Model: `PlaybackProgress` in `miramedia/playback/models.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, `movie_file_id` to `movie_file.id`, and `episode_file_id` to `episode_file.id`. All CASCADE.
- Unique: partial indexes on (`user_id`, `movie_file_id`) and (`user_id`, `episode_file_id`).
- Checks: `playback_progress_file_xor`. Exactly one of the two file columns has a value.
- Indexes: (`user_id`, `updated_at` descending).

| Column | Type | Meaning |
|---|---|---|
| `user_id` | uuid | Owner |
| `movie_file_id`, `episode_file_id` | uuid, null | File |
| `position_ms`, `duration_ms` | integer | Position and length in milliseconds |
| `completed` | boolean | The user finished the file. |
| `updated_at` | timestamptz | Last report |
| `sampled_at` | timestamptz, null | Time of the position at the client |

### `media_watch_state`

The watched state of one user for one movie or episode. Prune reads this table.

- Model: `MediaWatchState` in `miramedia/playback/models.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, `movie_id` to `movie.id`, and `episode_id` to `episode.id`. All CASCADE.
- Unique: partial indexes on (`user_id`, `movie_id`) and (`user_id`, `episode_id`).
- Checks: `media_watch_state_media_xor` requires exactly one of the two media columns. `media_watch_state_source_valid` limits `source`.

| Column | Type | Meaning |
|---|---|---|
| `user_id` | uuid | Owner |
| `movie_id`, `episode_id` | uuid, null | Media |
| `watched` | boolean | Watched state |
| `play_count` | integer | Number of completed plays |
| `source` | varchar(10) | `derived` (from playback) or `manual` (from the user) |
| `watched_at` | timestamptz, null | Watch time |
| `updated_at` | timestamptz | Last change |

### `watchlist`

A private list of one user.

- Model: `Watchlist` in `miramedia/watchlists/models.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Unique: `uq_watchlist_user_name_lower` on (`user_id`, `lower(name)`). Names are unique per user without case.
- Columns: `name` (varchar(255)), `description` (varchar(2000), null), `created_at`, and `updated_at` (timestamptz).

### `watchlist_item`

One ordered entry of a watchlist.

- Model: `WatchlistItem` in `miramedia/watchlists/models.py`.
- Primary key: `id`.
- Foreign keys: `watchlist_id` to `watchlist.id`, `movie_id` to `movie.id`, `show_id` to `show.id`, and `episode_id` to `episode.id`. All CASCADE.
- Unique: (`watchlist_id`, `position`), which PostgreSQL examines at the end of a statement, and one partial index for each media column with `watchlist_id`.
- Checks: `watchlist_item_media_xor`. Exactly one of the three media columns has a value.

| Column | Type | Meaning |
|---|---|---|
| `watchlist_id` | uuid | Parent list |
| `position` | integer | Order. Deletes can leave gaps. |
| `movie_id`, `show_id`, `episode_id` | uuid, null | Media |
| `created_at` | timestamptz | Time of the add |

The unique index on `position` is not deferrable. A reorder first moves all items to positions above the current maximum, and then writes the final positions.

### `viewing_sync_cursor`

The poll position for one user at an external media server.

- Model: `ViewingSyncCursor` in `miramedia/viewing_sync/models.py`.
- Primary key: (`connector`, `connector_user_id`).
- Foreign keys: None.
- Columns: `connector` (varchar(32), the connector with the write options, for example `jellyfin+watched`, or the push position, for example `jellyfin>push`), `connector_user_id` (varchar(64)), `min_last_played_date` (timestamptz, null), and `updated_at` (timestamptz).

### `viewing_sync_run`

One run of viewing sync.

- Model: `ViewingSyncRun` in `miramedia/viewing_sync/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Indexes: `started_at`.

| Column | Type | Meaning |
|---|---|---|
| `connector` | varchar(32) | Connector name |
| `started_at` | timestamptz | Start |
| `finished_at` | timestamptz, null | End |
| `status` | varchar(16) | `running`, `success`, `partial`, or `error`. No check constraint. |
| `metrics` | jsonb | JSON object of counters from `ViewingSyncMetrics` in `miramedia/viewing_sync/schemas.py`, for example `users_seen`, `items_seen`, `unique_matches`, `quarantine_count`, and `errors` |
| `error_redacted` | text, null | Error text after redaction |

### `viewing_sync_proposal`

One change that viewing sync proposes. With the matching write option, the run also applies it.

- Model: `ViewingSyncProposal` in `miramedia/viewing_sync/models.py`.
- Primary key: `id`.
- Foreign keys: `run_id` to `viewing_sync_run.id`, CASCADE. `miramedia_user_id`, `media_id`, and `file_id` are soft references.
- Indexes: `run_id`, (`connector`, `connector_user_id`, `connector_item_id`).

| Column | Type | Meaning |
|---|---|---|
| `connector`, `connector_user_id`, `connector_item_id` | varchar(32), varchar(64), varchar(64) | External identity |
| `miramedia_user_id` | uuid, null | Mapped local user |
| `media_kind`, `media_id`, `file_id` | varchar(16), uuid, uuid, all null | Matched media |
| `action` | varchar(32) | `upsert_progress`, `set_derived_watched`, `skip_manual`, `skip_noise_floor`, `skip_local_newer`, `skip_no_op`, or `quarantine` |
| `reason`, `conflict_reason` | varchar(64), null | Reason codes |
| `match_confidence` | varchar(16), null | `unique`, `ambiguous`, or `unmatched` |
| `payload_digest` | varchar(64) | Digest of the external state. Used to find items without a change. |
| `position_ms`, `duration_ms`, `completed` | integer, integer, boolean, all null | Proposed values |
| `remote_at` | timestamptz, null | Time at the external server |
| `created_at` | timestamptz | Row creation |
| `applied_at` | timestamptz, null | Time of the write into MiraMedia |

### `viewing_sync_quarantine`

An external item that viewing sync cannot match.

- Model: `ViewingSyncQuarantine` in `miramedia/viewing_sync/models.py`.
- Primary key: `id`.
- Foreign keys: `run_id` to `viewing_sync_run.id`, CASCADE.
- Indexes: `run_id`, `created_at`.

| Column | Type | Meaning |
|---|---|---|
| `reason` | varchar(32) | `unmapped_user`, `missing_provider_ids`, `zero_matches`, `ambiguous_matches`, `multi_episode`, `no_playable_file`, or `clock_skew` |
| `connector_user_id`, `connector_item_id` | varchar(64) | External identity |
| `item_type` | varchar(16) | External item type |
| `provider_ids` | jsonb | JSON object of provider name to ID |
| `candidate_mira_ids` | jsonb | JSON array of local media IDs |
| `title`, `series_name` | text (`series_name` null) | Display data |
| `year`, `season`, `episode` | integer, null | Display data |
| `created_at` | timestamptz | Row creation |

### `arr_id_map`

A stable integer ID for a MiraMedia UUID. The Sonarr and Radarr compatible API needs integers.

- Model: `ArrIdMap` in `miramedia/subtitles/arr_ids.py`.
- Primary key: `id` (integer, automatic).
- Foreign keys: None. `entity_uuid` is a soft reference.
- Unique: `uq_arr_id_map_entity` on (`entity_type`, `entity_uuid`).
- Columns: `entity_type` (varchar: `series`, `episode`, `episode_file`, `movie`, or `movie_file`) and `entity_uuid` (uuid).

## Auth and request tables

```mermaid
erDiagram
    user ||--o{ oauth_account : "CASCADE"
    user ||--o{ user_api_tokens : "CASCADE"
    user ||--o{ calendar_feed_tokens : "CASCADE"
    user ||--o{ user_session : "CASCADE"
    user ||--o| user_second_factor : "CASCADE"
    user ||--o{ saved_view : "CASCADE"
    user ||--o| trakt_account : "CASCADE"
    user |o--o{ media_request : "requested_by SET NULL"
    user |o--o{ media_request : "decided_by SET NULL"
    movie |o--o{ media_request : "SET NULL"
    show |o--o{ media_request : "SET NULL"
    media_request |o..o{ seerr_request_action : "soft local_request_id"
    user {
        uuid id PK
        varchar email UK
    }
    auth_startup_migration {
        varchar name PK
    }
```

### `user`

A local account.

- Model: `User` in `miramedia/auth/db.py`.
- Primary key: `id`.
- Foreign keys: None.
- Unique: `email`, and `uq_user_email_lower` on `lower(email)`. Two accounts cannot have addresses that differ only in case.

| Column | Type | Meaning |
|---|---|---|
| `email` | varchar(320) | Login name |
| `hashed_password` | varchar(1024) | Password hash |
| `is_active` | boolean | The account can log in. |
| `is_superuser` | boolean | Administrator |
| `is_verified` | boolean | The account is approved. |
| `last_login_at` | timestamptz, null | Last login |
| `movie_libraries`, `show_libraries` | json, null | Names of the libraries that the user can see. Null means each library. |
| `credentials_changed_at` | timestamptz, null | Last password change. The session check refuses a session that was issued before the second of this value in the user record. |

### `oauth_account`

A link between a user and an external identity.

- Model: `OAuthAccount` in `miramedia/auth/db.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Unique: `uq_oauth_account_oauth_name_account_id` on (`oauth_name`, `account_id`). One external identity belongs to one user.
- Indexes: `user_id`, `oauth_name`, `account_id`.

| Column | Type | Meaning |
|---|---|---|
| `oauth_name` | varchar(100) | Provider key |
| `account_id`, `account_email` | varchar(320) | Identity at the provider |

The database does not hold provider tokens.

### `revoked_session`

A session that a logout ended before its expiry time.

- Model: `RevokedSession` in `miramedia/auth/db.py`.
- Primary key: `token_hash`.
- Foreign keys: None.
- Indexes: `expires_at`.

| Column | Type | Meaning |
|---|---|---|
| `token_hash` | varchar(64) | SHA-256 of the session token. The database never holds the token itself. |
| `expires_at` | timestamptz | The end of the session. A later logout deletes expired rows. |

### `user_session`

A login that the user can see and end.

- Model: `UserSession` in `miramedia/auth/db.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id` (CASCADE).
- Unique: `token_hash`.
- Indexes: `user_id`, `expires_at`.

| Column | Type | Meaning |
|---|---|---|
| `token_hash` | varchar(64) | SHA-256 of the session token |
| `user_agent` | varchar(300) | Browser or app. Null for a session from before this table |
| `created_at`, `last_used_at`, `expires_at` | timestamptz | Login, last use, and end of the session |

### `user_second_factor`

The second login factor of a user.

- Model: `UserSecondFactor` in `miramedia/auth/second_factor.py`.
- Primary key: `user_id`.
- Foreign keys: `user_id` to `user.id` (CASCADE).
- Indexes: None.

| Column | Type | Meaning |
|---|---|---|
| `secret` | varchar(64) | Shared secret in Base32 |
| `created_at`, `confirmed_at` | timestamptz | Start of the setup, and the first correct code |
| `last_step` | bigint | Time step of the last accepted code |
| `recovery_codes` | JSON | SHA-256 hashes of the unused codes |

### `user_api_tokens`

A personal API token.

- Model: `UserApiToken` in `miramedia/auth/api_tokens.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Unique: `token_hash`.
- Indexes: `user_id`.

| Column | Type | Meaning |
|---|---|---|
| `name` | varchar(120) | Label from the user |
| `token_hash` | varchar(64) | SHA-256 of the token. The database never holds the token itself. |
| `preview` | varchar(16) | Last 4 characters |
| `scopes` | jsonb | JSON array of scope names. An empty array gives no access to scoped routes. |
| `created_at` | timestamptz | Creation |
| `last_used_at` | timestamptz, null | Last use. Written at most once in 60 seconds for each token. |
| `expires_at` | timestamptz, null | Expiry. NULL means "no expiry". |

A password change deletes all tokens of the user.

### `calendar_feed_tokens`

A private calendar link. Its secret opens only the calendar feed.

- Model: `CalendarFeedToken` in `miramedia/auth/calendar_tokens.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Unique: `token_hash`.
- Indexes: `user_id`.
- Columns: the same as `user_api_tokens`, but without `scopes`.

A password change deletes all calendar links of the user.

### `trakt_account`

The Trakt account of a user, for viewing sync.

- Model: `TraktAccount` in `miramedia/viewing_sync/trakt/accounts.py`.
- Primary key: `user_id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Columns: `access_token` (text), `refresh_token` (text), `expires_at` (timestamptz), and `connected_at` (timestamptz). The tokens are in clear text, because Trakt needs them. Both are empty after Trakt ended the connection.

### `saved_view`

A named filter, search, sort, and group of one list.

- Model: `SavedView` in `miramedia/saved_views/models.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user.id`, CASCADE.
- Unique: `uq_saved_view_user_list_name` on (`user_id`, `list_name`, `lower(name)`).
- Columns: `list_name` varchar(40), `name` varchar(80), `query` varchar(4000) with the URL parameters of the list, and `created_at` timestamptz.

### `auth_startup_migration`

A marker for an auth data change that runs once at startup, not in Alembic.

- Model: `AuthStartupMigration` in `miramedia/auth/startup_migrations.py`.
- Primary key: `name` (varchar(128)).
- Foreign keys: None.
- Column: `completed_at` (timestamptz).

The only name is `admin_emails_superuser_promotion`. See "Startup data changes".

### `media_request`

A request for a movie or a show, native or from Seerr.

- Model: `MediaRequest` in `miramedia/requests/models.py`.
- Primary key: `id`.
- Foreign keys: `movie_id` to `movie.id`, `show_id` to `show.id`, `requested_by_id` to `user.id`, and `decided_by_id` to `user.id`. All SET NULL.
- Unique: `seerr_request_id`. Native rows hold NULL.
- Checks: `media_request_type_matches_fk`, `media_request_status_valid`, `media_request_media_type_valid`, `media_request_source_valid`.
- Indexes: `status`, (`status`, `media_type`), and each foreign key column.

| Column | Type | Meaning |
|---|---|---|
| `media_type` | varchar(10) | `movie` or `show`. A movie request cannot have a `show_id`. A show request cannot have a `movie_id`. |
| `title`, `external_id`, `metadata_provider` | varchar | Requested title. The API accepts at most 1,000 characters for the title and 255 for the other two. |
| `imdb_id` | varchar, null | IMDb ID |
| `movie_id`, `show_id` | uuid, null | Library title after fulfilment |
| `season_numbers` | json, not null, default `[]` | Seasons of a show. An empty list means the whole show |
| `status` | varchar(20) | See the state table. |
| `wanted_quality` | integer, null | Requested quality number |
| `requested_by_id`, `decided_by_id` | uuid, null | Users |
| `note` | varchar, null | Note. The API accepts at most 5,000 characters. |
| `source` | varchar(10) | `native` or `seerr` |
| `tmdb_id`, `seerr_request_id`, `seerr_media_id` | integer, null | External IDs |
| `created_at`, `updated_at` | timestamptz | Row times |

| `status` value | Meaning |
|---|---|
| `pending` | The request waits for a decision. |
| `approved` | An administrator or a rule approved it. |
| `downloading` | A download is active. |
| `downloaded` | The media is available. |
| `rejected` | The request was refused. |

### `seerr_request_action`

A queued change for a Seerr server. The app writes it in the same transaction as the local change and sends it later.

- Model: `SeerrRequestAction` in `miramedia/requests/models.py`.
- Primary key: `id`.
- Foreign keys: None. `local_request_id` is a soft reference, so a delete action survives the local request.
- Unique: `uq_seerr_request_action_local_seq` on (`local_request_id`, `sequence`).
- Checks: `seerr_request_action_kind_valid`.
- Indexes: (`seerr_request_id`, `sequence`), `local_request_id`.

| Column | Type | Meaning |
|---|---|---|
| `local_request_id` | uuid | Local request |
| `seerr_request_id`, `seerr_media_id` | integer, null | Seerr IDs |
| `kind` | varchar(20) | `approve`, `decline`, `delete`, or `mark_available` |
| `sequence` | integer | Order for one request |
| `attempt_count` | integer | Send attempts |
| `next_attempt_at` | timestamptz, null | Next attempt |
| `claim_token`, `claim_expires_at` | uuid and timestamptz, null | Lease of the sender |
| `http_succeeded_at` | timestamptz, null | Seerr accepted the call. |
| `acked_at` | timestamptz, null | The action is complete. NULL means "open". |
| `created_at` | timestamptz | Row creation |

## Operations tables

```mermaid
erDiagram
    user ||--o{ encode_preview_run : "CASCADE"
    encode_preview_run ||--o{ encode_preview_item : "CASCADE"
    movie_file |o..o{ encode_job : "soft file_id"
    episode_file |o..o{ encode_job : "soft file_id"
    encode_queue_state {
        varchar id PK
        boolean paused
    }
    prune_run {
        uuid id PK
        jsonb items
    }
    notification {
        uuid id PK
        uuid user_id FK
        text event_key UK
    }
    notification_receipt {
        uuid user_id PK
        uuid notification_id PK
        boolean read
    }
    notification_mute {
        uuid user_id PK
        text category PK
    }
    notification_delivery_health {
        text provider_id PK
    }
    scheduler_worker_health {
        text role PK
    }
    system_config_override {
        int id PK
        int revision
    }
    activity_log {
        uuid id PK
    }
```

### `encode_job`

One queued or finished encode of one library file.

- Model: `EncodeJob` in `miramedia/encode/models.py`.
- Primary key: `id`.
- Foreign keys: None. (`kind`, `file_id`) is a soft reference to `movie_file` or `episode_file`.
- Unique: partial index `uq_encode_job_active_file` on (`kind`, `file_id`) where `status` is `pending` or `running`. A file has at most one active job.
- Checks: `ck_encode_job_kind`, `ck_encode_job_status`.
- Indexes: (`status`, `created_at`), (`kind`, `file_id`).

| Column | Type | Meaning |
|---|---|---|
| `kind` | varchar(16) | `movie` or `episode` |
| `file_id` | uuid | File row |
| `status` | varchar(16) | `pending`, `running`, `completed`, `failed`, or `cancelled` |
| `executor`, `external_ref` | varchar(32), varchar null | Encoder type (`native`) and its reference |
| `policy_snapshot` | jsonb | Encode settings at the claim: the keys of `[encode]` without `native`, plus `crf` and `preset` |
| `source_path`, `working_path` | varchar, null | Input and temporary output |
| `progress_pct` | double precision | Progress in percent |
| `fps`, `speed`, `eta_seconds` | double precision, varchar, integer, all null | Live encoder data |
| `source_size_bytes`, `output_size_bytes` | bigint (`output_size_bytes` null) | Sizes |
| `source_mtime_ns` | bigint, null | Modification time of the source, in nanoseconds. Together with the size it identifies the file of the attempt. |
| `error` | text, null | Error |
| `claim_token`, `heartbeat_at` | uuid and timestamptz, null | Worker claim |
| `cancel_requested` | boolean | A user asked to stop the job. |
| `attempt_count` | integer | Number of claims |
| `created_at` | timestamptz | Row creation |
| `started_at`, `finished_at` | timestamptz, null | Run times |

### `encode_queue_state`

The pause switch of the encode queue. Singleton.

- Model: `EncodeQueueState` in `miramedia/encode/models.py`.
- Primary key: `id`, always `current` (`ck_encode_queue_state_current`).
- Foreign keys: None.
- Column: `paused` (boolean).

### `encode_preview_run`

One encode preview report. The app allows one active run in the whole system.

- Model: `EncodePreviewRun` in `miramedia/encode/models.py`.
- Primary key: `id`.
- Foreign keys: `owner_user_id` to `user.id`, CASCADE.
- Unique: partial index `uq_encode_preview_run_global_active` on a constant, and partial index `uq_encode_preview_run_owner_active` on `owner_user_id`. Both apply where `wrapper_status` is `queued` or `running`.
- Checks: `limit_files` is 1 to 2000. `time_budget_seconds` is above 0 and at most 1800. `processed_count` and `restart_count` are 0 or more. `schema_version` is 1. Other checks limit `kind`, the two status columns, their pairs, `truncation_reason`, and `failure_reason`.
- Indexes: `owner_user_id`, (`owner_user_id`, `created_at`).

| Column | Type | Meaning |
|---|---|---|
| `owner_user_id` | uuid | Owner |
| `kind` | varchar(16), null | `movie`, `episode`, or NULL for both |
| `limit_files`, `time_budget_seconds` | integer, double precision | Limits of the run |
| `wrapper_status` | varchar(16), null | `queued`, `running`, `failed`, or `expired` |
| `engine_status` | varchar(16), null | `completed` or `cancelled` |
| `restart_count`, `not_before` | integer, timestamptz null | Restart data after a lost worker |
| `claim_token`, `claim_owner`, `lease_expires_at` | uuid, uuid, timestamptz, all null | Lease |
| `cancel_requested`, `cancel_acknowledged_at` | boolean, timestamptz null | Cancellation |
| `policy_snapshot` | jsonb, null | Frozen `PreflightPolicy` |
| `processed_count` | integer | Checked files |
| `counts` | jsonb | JSON object: `matches`, `skipped_hdr`, `would_encode`, `probe_failed`, `source_missing` |
| `counts_complete` | boolean | The counts are final. |
| `truncated`, `truncation_reason` | boolean, varchar(16) null | `file_cap` or `time_cap` |
| `caveats` | jsonb | JSON array of caveat codes from `PreflightCaveat` in `miramedia/encode/preflight_schemas.py` |
| `failure_reason`, `failure_class` | varchar(32), varchar(128), both null | `worker_error`, `restart_exhausted`, `owner_lost_during_cancel`, or `not_claimed`, and the exception class |
| `schema_version` | integer | Report format, 1 |
| `created_at`, `queued_at` | timestamptz | Queue times |
| `started_at`, `finished_at`, `retain_until`, `expired_at` | timestamptz, null | Run and retention times |

The check `ck_encode_preview_run_status_pair` allows these pairs only:

| `wrapper_status` | `engine_status` | Meaning |
|---|---|---|
| `queued` | NULL | The run waits. |
| `running` | NULL | A worker holds the lease. |
| `failed` | NULL | The run failed. |
| NULL | `completed` or `cancelled` | The engine finished and the report is available. |
| `expired` | NULL, `completed`, or `cancelled` | The report data is deleted. The row stays as a marker for 1 hour. |

### `encode_preview_item`

One file in an encode preview report.

- Model: `EncodePreviewItem` in `miramedia/encode/models.py`.
- Primary key: `id`.
- Foreign keys: `run_id` to `encode_preview_run.id`, CASCADE.
- Unique: (`run_id`, `ordinal`).
- Indexes: `run_id`.
- Columns: `ordinal` (integer) is the order. `payload` (jsonb) is a `PreflightItem`: `kind`, `file_id`, `disposition`, `mismatch_reason`, `source_size_bytes`, `probed`, `track_changes`, `caveats`, `error_class`. The payload holds no file path.

### `prune_run`

The record of one prune run, real or dry.

- Model: `PruneRun` in `miramedia/prune/models.py`.
- Primary key: `id`.
- Foreign keys: None.

| Column | Type | Meaning |
|---|---|---|
| `started_at` | timestamptz | Start |
| `finished_at` | timestamptz, null | End |
| `dry_run` | boolean | The run deleted nothing. |
| `trigger` | varchar | `scheduled` or `manual` |
| `eligible_count`, `selected_count`, `deleted_count` | integer | Counts |
| `freed_bytes` | bigint | Freed disk space |
| `error` | text, null | Errors, joined |
| `items` | jsonb | JSON array of `{"kind", "media_id", "title", "size_bytes", "reason"}` for the selected media |

### `notification`

An in-app notification.

- Model: `Notification` in `miramedia/notifications/models.py`.
- Primary key: `id`.
- Foreign keys: `user_id` to `user`, with delete cascade. Null means that the message is for superusers.
- Indexes: `timestamp` descending, and a unique constraint on `event_key`.
- Columns: `message` (varchar), `timestamp` (timestamptz), `category` (varchar 16, `library`, `requests`, or `system`), and `event_key` (varchar 200, null).

### `notification_receipt`

The state of one notification for one user. A notification without a receipt is not in the inbox of the user.

- Model: `NotificationReceipt` in `miramedia/notifications/models.py`.
- Primary key: `user_id` and `notification_id`.
- Foreign keys: `user_id` to `user`, and `notification_id` to `notification`. Both with delete cascade.
- Indexes: `notification_id`.
- Columns: `read` (boolean, default false).

### `notification_mute`

A category that a user turned off for the own inbox.

- Model: `NotificationMute` in `miramedia/notifications/models.py`.
- Primary key: `user_id` and `category`.
- Foreign keys: `user_id` to `user`, with delete cascade.
- Columns: No other columns.

### `notification_delivery_health`

The last delivery result of each external notification provider.

- Model: `NotificationDeliveryHealth` in `miramedia/notifications/delivery_health.py`.
- Primary key: `provider_id`.
- Foreign keys: None.
- Checks: the pair of provider and outcome, the format of `error_class`, `attempt_revision` 0 or more, and `generation` 1 or more.

| Column | Type | Meaning |
|---|---|---|
| `provider_id` | text | `email`, `gotify`, `ntfy`, `pushover`, `webhook`, or `suppression` |
| `outcome` | text | `success` or `failure` for a provider. `suppressed` for `suppression`. |
| `error_class` | text, null | Exception class name. Present only for `failure`. |
| `attempt_revision` | integer | Settings revision of the attempt |
| `generation` | bigint | Write counter |
| `observed_at` | timestamptz | Database clock at the write |

### `scheduler_worker_health`

The health of each scheduler worker role.

- Model: `SchedulerWorkerHealth` in `miramedia/scheduler_worker_health.py`.
- Primary key: `role`.
- Foreign keys: None.
- Checks: the values of `role`, `phase`, and `stop_reason`, the format of `error_class`, and the fields that each phase allows.

| Column | Type | Meaning |
|---|---|---|
| `role` | text | `tasks`, `encode`, or `preview` |
| `phase` | text | `starting`, `running`, `stopped`, or `failed` |
| `owner_epoch`, `owner_token` | bigint, uuid | Leader identity. An old leader cannot replace the row of a newer leader. |
| `observed_at` | timestamptz | Last heartbeat, from the database clock |
| `error_class` | text, null | Present only for `failed` |
| `stop_reason` | text, null | Present only for `stopped`: `graceful`, `fail_stop`, `leadership_lost`, or `not_started` |

### `system_config_override`

Settings that an administrator saved in the UI. Singleton.

- Model: `SystemConfigOverride` in `miramedia/settings/models.py`.
- Primary key: `id`, always 1 (`system_config_override_singleton`).
- Foreign keys: None.

| Column | Type | Meaning |
|---|---|---|
| `overrides` | jsonb | JSON object. The keys are config section names. The values are partial sections. |
| `revision` | integer | Optimistic lock. A save must name the current revision. |
| `updated_at` | timestamptz | Last save |

### `activity_log`

Application log records for the Logs page.

- Model: `ActivityLog` in `miramedia/logs/models.py`.
- Primary key: `id`.
- Foreign keys: None.
- Indexes: `level`, `module`, `timestamp`, and a BRIN index on `timestamp`.

| Column | Type | Meaning |
|---|---|---|
| `timestamp` | timestamptz | Record time |
| `level` | varchar(10) | Log level |
| `module` | varchar(255) | Logger name |
| `message` | text | Formatted message |
| `correlation_id` | varchar(36), null | Request correlation ID |
| `extra` | jsonb, null | Reserved. `DatabaseLogHandler` does not write it. |

## Cross-table invariants

### Integrity rules

| ID | Requirement |
|---|---|
| REQ-DATA-020 | The pair (`external_id`, `metadata_provider`) must be unique in `show` and in `movie`. |
| REQ-DATA-021 | A season number must be unique in a show. An episode number must be unique in a season. |
| REQ-DATA-022 | Deletion of a show must delete its seasons, episodes, episode files, and all rows that depend on them through a CASCADE key. |
| REQ-DATA-023 | Deletion of a movie must delete its files, subtitle records, watch states, and watchlist items. |
| REQ-DATA-024 | Deletion of a show or a movie must keep its `media_request` rows and set the media column to NULL. |
| REQ-DATA-025 | Deletion of a torrent row must keep the media file rows with `import_status` `imported` and set their `torrent_id` to NULL. `TorrentService.delete_torrent` first deletes the linked file rows with any other `import_status`. |
| REQ-DATA-026 | Two files of one episode or one movie must not have the same `quality`, `codec`, `variant`, and `extra`. |
| REQ-DATA-027 | A BitTorrent row must have a hash of 40 characters. A Usenet row must have a job ID that is not empty. |
| REQ-DATA-028 | `torrent_history` must have at most one row for each info hash and must survive deletion of the torrent and the title. |
| REQ-DATA-029 | A `playback_progress`, `media_watch_state`, or `watchlist_item` row must refer to exactly one media row. |
| REQ-DATA-030 | A user must have at most one progress row for each file and at most one watch state for each movie or episode. |
| REQ-DATA-031 | A watchlist must not contain the same movie, show, or episode twice. Two items must not have the same position. |
| REQ-DATA-032 | One library file must have at most one encode job in `pending` or `running`. |
| REQ-DATA-033 | The whole system must have at most one encode preview in `queued` or `running`. |
| REQ-DATA-034 | A singleton table must reject a second row through its check constraint. |
| REQ-DATA-035 | A settings save must fail when the stored `revision` differs from the revision that the caller read. |
| REQ-DATA-036 | One external identity (`oauth_name`, `account_id`) must belong to one user only. |
| REQ-DATA-037 | `import_queue_bootstrap` must be written in the same transaction as the full rebuild of `import_queue_item`. |

The application keeps these derived values correct. The database does not check them:

- `episode.downloaded`, `movie.downloaded`, and the counts and `list_progress_status` in `show`.
- `indexer_site.available_urls`, which follows `mirrors`.
- `import_queue_item`, which follows torrents, scan rows, and history.
- `media_file_inventory`, which follows the disk.

### Data that belongs to a user

| Table | User column | Result of user deletion |
|---|---|---|
| `oauth_account` | `user_id` | Deleted |
| `user_api_tokens` | `user_id` | Deleted |
| `calendar_feed_tokens` | `user_id` | Deleted |
| `user_session` | `user_id` | Deleted |
| `user_second_factor` | `user_id` | Deleted |
| `saved_view` | `user_id` | Deleted |
| `trakt_account` | `user_id` | Deleted |
| `playback_progress` | `user_id` | Deleted |
| `media_watch_state` | `user_id` | Deleted |
| `watchlist` and its `watchlist_item` rows | `user_id` | Deleted |
| `encode_preview_run` and its `encode_preview_item` rows | `owner_user_id` | Deleted |
| `media_request` | `requested_by_id`, `decided_by_id` | Kept. The column becomes NULL. |
| `viewing_sync_proposal` | `miramedia_user_id` (soft) | Kept until retention or deletion of the run |
| `viewing_sync_cursor`, `viewing_sync_quarantine` | `connector_user_id`, an external ID | Kept |

| ID | Requirement |
|---|---|
| REQ-DATA-040 | Deletion of a user must delete the external identities, API tokens, progress, watch states, watchlists, and encode previews of the user. |
| REQ-DATA-041 | Deletion of a user must keep the requests of the user and clear the user columns. |
| REQ-DATA-042 | The database must store only the SHA-256 hash and a short preview of an API token. |

### Retention

| Table | Rule | Owner |
|---|---|---|
| `activity_log` | `[misc] log_retention_days`, default 30. A value of 0 or less stops the cleanup. | [System](domains/system.md) |
| `indexer_query_result` | `[misc] indexer_query_result_retention_days`, default 7. A value of 0 or less stops the cleanup. | [Indexers](domains/indexers.md) |
| `notification` | Rows that no user has as unread and that are older than the notification setting `retention_days`, default 30. A value of 0 or less stops the cleanup. | [Notifications and events](domains/notifications-and-events.md) |
| `manual_parse_token` | 30 minutes, or first use. A download refuses an older token. | [Downloads](domains/downloads.md) |
| `feed_item` | 14 days, and at most the newest 5000 rows for each source | [Feeds](domains/feeds.md) |
| `viewing_sync_proposal`, `viewing_sync_quarantine` | 14 days by default, only when the table has more than 5000 rows | [Viewing sync](domains/viewing-sync.md) |
| `encode_preview_run`, `encode_preview_item` | Report for 24 hours, marker row for 1 hour more, and room for at most 20 stored reports | [Encode](domains/encode.md) |
| `prune_run` | 180 days after the end | [Prune](domains/prune.md) |
| `encode_job` | A failed or cancelled job with a newer job for the same file: 180 days after the end | [Encode](domains/encode.md) |
| `seerr_request_action` | Sent actions of a deleted request: 180 days | [Requests](domains/requests.md) |
| `viewing_sync_run` | 180 days after the start | [Viewing sync](domains/viewing-sync.md) |
| `torrent` | Startup deletes rows without a media file. | [Downloads](domains/downloads.md) |

These rows stay forever: `torrent_history`, because the Imports page shows it; completed rows of `encode_job`, because the Encodes page adds the saved space; and `arr_id_map`, because an outside client can store its numbers.

## Migrations

### Setup

- `alembic.ini` sets `script_location = alembic` and a log format. It has no database URL.
- `alembic/env.py` imports every model module and uses `Base.metadata` as the target.
- `resolve_migration_url_raw` in `miramedia/database/migration_url.py` returns `DATABASE_URL` when it is set. Otherwise it builds a psycopg URL from `[database]`.
- `migration_url_for_alembic_config` doubles each `%`, because the Alembic config parser treats `%` as special.
- Online mode uses `NullPool` and one transaction for the complete upgrade. The environment does not set a transaction for each migration.
- `include_object` ignores a table named `apscheduler_jobs`. No current code uses that table.
- The template is `alembic/script.py.mako`.

### Names and structure of a revision

- The file name is `<revision ID>_<short description>.py` in `alembic/versions/`.
- Each revision sets `revision` and one `down_revision`. The history is linear, without branches or merges.
- The revision IDs have 12 characters. Some contain letters that are not hexadecimal. No code checks the format.
- The alphabetic order of the files is not the order of the history. Use `down_revision`.

### How migrations run

1. The container starts `scripts/startup.sh` in the `api` role.
2. The script prepares the configuration and the file permissions.
3. The script runs `alembic upgrade head`.
4. If the command fails, the script prints a FATAL message and exits with code 1. The backend does not start. The compose restart policy starts the container again.
5. If the command succeeds, the script starts Uvicorn.
6. `start_persistence` in `miramedia/startup.py` creates the engines, creates the `dbos` schema, warms the request pool, seeds the indexer sites, deletes orphaned torrents, and applies the settings overrides.

The `scheduler` role does not run migrations. The API container must finish its migrations first. The supported upgrade order is:

1. Stop the old scheduler.
2. Upgrade the API and wait for its health check.
3. Start the scheduler at the same application version.

Revision `d0e1f2a3b4c5` states that a mix of old and new writers is not supported. An old writer fails on the new column that has no default.

The detailed health check compares the revision in `alembic_version` with the head in the code. [API](api.md) describes the route.

### Rules for a new model or column

1. Add the model to its domain module.
2. Import the model in `alembic/env.py`. Autogenerate does not see a model that is not imported.
3. Create a revision with `uv run --python 3.13 alembic revision --autogenerate -m "description"`.
4. Read the generated file. Remove operations that you do not intend, mainly drops of the indexes that only the migrations define. See "Known gaps".
5. Give a new NOT NULL column a server default, or fill it in the same revision.
6. If the revision empties `import_queue_item`, delete the row in `import_queue_bootstrap` too. `tests/test_import_queue_migration_guard.py` checks this rule for revisions from `f4a5b6c7d8e9` on.
7. Do not read the application configuration in a new data migration. Revision `g5c6d7e8f9a0` records this decision after the problem with `c8d2e3f4a5b6`.
8. Write a downgrade, or raise an error that says why it is not possible.

### Schema and data migrations

A "data" entry in the table below means that the revision changes rows. Two revisions read the application configuration:

- `c8d2e3f4a5b6` reads `[misc] download_specials`. Two databases at the same revision can therefore differ. The view `specials_skip_audit` lets an operator review the result.
- `s7t8u9v0w1x2` reads the Jellyfin user map from `[viewing_sync.jellyfin]`.

Both stop the upgrade with an error when the configuration cannot load.

### All revisions in order

| # | Revision | Description | Type | Change |
|---|---|---|---|---|
| 1 | `3ae9e0afdc49` | Initial schema | Schema | Squash of 19 earlier migrations as raw SQL. Creates 26 tables, 3 enum types, 2 extensions, and the indexes. |
| 2 | `b7c1d2e3f4a5` | Import queue bucket rank | Schema, data | Adds `import_queue_item.bucket_rank`, changes the sort index, and empties the table. |
| 3 | `c8d2e3f4a5b6` | Persist specials skip | Data | When `download_specials` is off, marks season 0 and its episodes that are not downloaded as skipped. |
| 4 | `e1f2a3b4c5d6` | Settings revision | Schema | Adds `system_config_override.revision`. |
| 5 | `f3a4b5c6d7e8` | Normalize OAuth provider names | Schema, data | Stops when one external identity has several users. Deletes duplicates of one user. Adds the unique index on `oauth_account`. |
| 6 | `a1b2c3d4e5f7` | Add `arr_id_map` | Schema | Creates `arr_id_map`. |
| 7 | `g5c6d7e8f9a0` | Audit specials skip | Schema | Creates the view `specials_skip_audit`. Changes no rows. |
| 8 | `h6d7e8f9a0b1` | Playback progress | Schema | Creates `playback_progress`. |
| 9 | `j8e9f0a1b2c3` | User credentials changed at | Schema | Adds `user.credentials_changed_at`. |
| 10 | `k9f0a1b2c3d4` | Episode air time | Schema | Adds `episode.air_time`. |
| 11 | `l0a1b2c3d4e5` | Private watchlists | Schema, data | Creates `media_watch_state`, `watchlist`, and `watchlist_item`. Fills watch states from completed progress rows. |
| 12 | `m1a2b3c4d5e6` | Auth startup migration | Schema | Creates `auth_startup_migration`. |
| 13 | `n2b3c4d5e6f7` | Orphaned failed file indexes | Schema | Adds partial indexes on `episode_file` and `movie_file`. |
| 14 | `o3p4q5r6s7t8` | API token scopes | Schema | Adds `user_api_tokens.scopes`. Old tokens get no scopes and must be replaced. |
| 15 | `p4q5r6s7t8u9` | Observe-only feeds | Schema | Creates `feed_source` and `feed_item`. |
| 16 | `q5r6s7t8u9v0` | Viewing sync dry run | Schema | Creates `viewing_sync_cursor`, `viewing_sync_run`, `viewing_sync_proposal`, and `viewing_sync_quarantine`. |
| 17 | `r6s7t8u9v0w1` | Movie quality upgrades | Schema | Adds `movie.quality_upgrades` and `movie.upgrade_until_quality`. |
| 18 | `s7t8u9v0w1x2` | Viewing sync cursor for each user | Schema, data | Adds `viewing_sync_cursor.connector_user_id` to the primary key. Copies the old cursor to each mapped user. |
| 19 | `t8u9v0w1x2y3` | Unique Seerr request ID | Schema, data | Deletes duplicate Seerr mirrors in `media_request`. Keeps a linked row first, then the oldest. Adds the unique constraint. |
| 20 | `u9v0w1x2y3z4` | Source info hash | Schema, data | Adds `source_info_hash` to both file tables and fills it from `torrent.hash`. |
| 21 | `v0w1x2y3z4a5` | Indexer mirrors | Schema, data | Adds `indexer_site.mirrors` and fills it from `available_urls`. |
| 22 | `w1x2y3z4a5b6` | Prune | Schema, data | Creates `prune_run`. Adds `prune_exempt` to `movie` and `show`, and `media_watch_state.play_count`. Sets the count to 1 for watched rows. |
| 23 | `x2y3z4a5b6c7` | Encode queue | Schema, data | Creates `encode_job` and `encode_queue_state`. Inserts the singleton row. |
| 24 | `y3z4a5b6c7d8` | Show alternative titles | Schema | Adds `show.alternative_titles` and `show.custom_alternative_titles`. |
| 25 | `z4a5b6c7d8e9` | Usenet job identity | Schema | Changes `torrent.hash` from 40 to 255 characters and replaces its check. |
| 26 | `a6b7c8d9e0f1` | Seerr request action | Schema | Creates `seerr_request_action`. |
| 27 | `a7b8c9d0e1f2` | Feed retry schedule | Schema | Adds `feed_source.next_poll_at`. |
| 28 | `b8c9d0e1f2a3` | Encode preview reports | Schema | Creates `encode_preview_run` and `encode_preview_item`. |
| 29 | `c9d0e1f2a3b4` | Scheduler worker health | Schema | Creates `scheduler_worker_health` with five roles. |
| 30 | `d0e1f2a3b4c5` | Import queue search fields | Schema, data | Empties `import_queue_item` and adds `search_fields` without a default. |
| 31 | `e2f3a4b5c6d7` | Notification delivery health | Schema | Creates `notification_delivery_health`. |
| 32 | `f4a5b6c7d8e9` | Import queue bootstrap | Schema | Creates `import_queue_bootstrap`, empty. |
| 33 | `d1e2f3a4b5c6` | Replace taskiq with DBOS | Schema, data | Drops three taskiq tables. Replaces three old worker roles with `tasks`. Queued taskiq jobs are lost. |
| 34 | `f5a6b7c8d9e0` | Nullable seeders | Schema | Makes `indexer_query_result.seeders` nullable and rebuilds the sort index with NULL last. |
| 35 | `9e3d71c4ab52` | Account security | Schema | Stops when two accounts have the same email address in different case. Adds `uq_user_email_lower` and `revoked_session`. Drops the provider token columns of `oauth_account`. |
| 36 | `c41f0b7e93d8` | Usenet release key | Schema and data | Adds `torrent.release_key`. Deletes each `torrent_block` row and clears each `source_info_hash` that is no info-hash. |
| 37 | `5e2a90c7d416` | Playback sample time | Schema | Adds `playback_progress.sampled_at`. |
| 38 | `9d3b61f8e24a` | Encode source time | Schema | Adds `encode_job.source_mtime_ns`. |
| 39 | `4b8e17d2c6f9` | Scan ownership | Schema | Adds `scan_run.run_token` and `scan_run.heartbeat_at`. |
| 40 | `d07c5e92a1b4` | Import queue order | Schema | Creates `import_queue_write` and the sequence `import_queue_ticket_seq`. Adds `import_queue_bootstrap.ticket`. |
| 41 | `e93a5c07b2d1` | Title folder name | Schema | Adds `show.folder_name` and `movie.folder_name`. |
| 42 | `b81f4c6d09e7` | Library defaults | Schema and data | Gives the library name `Default` to titles without one. Sets the progress `skipped`. Adds an index on `last_metadata_check` to `show` and `movie`. |
| 43 | `52d2c1e81c75` | Release age | Schema and data | Lets `indexer_query_result.age` be null and changes stored ages to days. Clears the age of torrents in `feed_item`. Removes dead keys from the settings overrides. |
| 44 | `c1f07a9e3b64` | Subtitle records | Schema and data | Drops `subtitle_record`. Removes the subtitle paths from `media_file_inventory`. |
| 45 | `e47b1c9d5a20` | Viewing sync writes | Schema and data | Adds `viewing_sync_proposal.applied_at`. Deletes the proposals with the actions `delete_progress` and `clear_derived_watched`, and all cursors. |
| 46 | `d73e4107fd34` | Notification inboxes | Schema and data | Creates `notification_receipt` and `notification_mute`. Adds `category`, `user_id`, and `event_key` to `notification` and moves its `read` flag to a receipt for each active superuser. Permits `webhook` in `notification_delivery_health`. |
| 47 | `c54226fbf26d` | Several seasons of a request | Schema and data | Replaces `season_number` of `media_request` with the list `season_numbers`. The downgrade keeps one season, and it changes several seasons to the whole show. |
| 48 | `7a2f0c91be64` | Indexes that match the queries | Schema | Removes the repeated indexes of `media_file_inventory` and `encode_preview_item`, adds `ix_movie_imdb_id`, and makes the rule on list positions deferrable. The downgrade reverses each step. |
| 49 | `fcdb40fa3dbf` | Feed names and URLs | Schema and data | Adds `feed_source.name` and `uq_feed_item_source_url`. Deletes repeated `feed_item` rows without a GUID and an info-hash. |
| 50 | `3d9b6f0c8e17` | Quality upgrades for shows | Schema | Adds `quality_upgrades` and `upgrade_until_quality` to `show`, and `quality_upgrade_checked_at` to `show` and `movie`. |
| 51 | `f1d6082fb621` | Missing file check | Schema and data | Adds `missing_since` to `episode_file` and `movie_file`. Deletes the queue rows of kind `integrity`, so the queue is built again. |
| 52 | `e8a01fdc39ba` | Private calendar links | Schema | Creates `calendar_feed_tokens`. |
| 53 | `cbb9212b973b` | Saved views | Schema | Creates `saved_view`. |
| 54 | `b90013ac6571` | Trakt accounts | Schema | Creates `trakt_account`. |
| 55 | `8d3dec4e2649` | Library limits of users | Schema | Adds `movie_libraries` and `show_libraries` to `user`. |
| 56 | `c4e7a19d5b62` | Second factor and sessions | Schema | Creates `user_second_factor` and `user_session`. Head. |

### Downgrade

- The lowest supported revision is `3ae9e0afdc49`. Its `downgrade` raises `RuntimeError`. A downgrade below it would have to drop unrelated objects in `public`.
- `z4a5b6c7d8e9` refuses a downgrade when a Usenet row has a job ID that is not 40 characters long.
- `f3a4b5c6d7e8` refuses a downgrade when the unique index has an unexpected form.
- `c8d2e3f4a5b6` has a downgrade that does nothing. The old skip flags are lost.
- `f5a6b7c8d9e0` sets unknown seeders to 0 before it restores NOT NULL.
- `d1e2f3a4b5c6` does not recreate the taskiq tables.
- `s7t8u9v0w1x2` keeps only the newest cursor of all users.
- The other downgrades drop the added tables, columns, indexes, or view. The data in them is lost.
- The app never runs a downgrade. The recovery path is a backup. See [system](domains/system.md#back-up-and-restore).

### Startup data changes

Some data changes need the application and run in `start_persistence`, not in Alembic:

| Change | Runs | Repeat safety |
|---|---|---|
| Promotion of verified users in the deprecated setting `[auth] admin_emails` | At the first start with a nonempty list | An advisory lock and the row `admin_emails_superuser_promotion` in `auth_startup_migration`. After the row exists, a start promotes no user. |
| Seed of the preloaded indexer sites | Every start | [Indexers](domains/indexers.md) |
| Deletion of torrents without a media file | Every start | The query finds no rows on a second run. |
| Removal of disabled quality and codec names from `show` and `movie` preferences | Every start | The query finds no change on a second run. |

### Head audit

`scripts/migration_head_audit.py` has two modes:

| Command | Check |
|---|---|
| `make migration-head-audit` | The repository has exactly one Alembic head. No database is needed. |
| `python scripts/migration_head_audit.py --verify-db` | `alembic_version` in the database at `DATABASE_URL` equals the repository head. |

The job `postgres-integration` in `.github/workflows/gates.yml` runs the audit, upgrades a clean PostgreSQL 17 database to the head, runs the audit with `--verify-db`, and then runs the PostgreSQL tests. CI and the release workflow both use this job. [Quality and release](quality-and-release.md) owns the gates.

### Requirements for migrations

| ID | Requirement |
|---|---|
| REQ-DATA-050 | The API container must run `alembic upgrade head` before the backend starts. |
| REQ-DATA-051 | The API container must not start the backend when a migration fails. |
| REQ-DATA-052 | The scheduler role must not run migrations. |
| REQ-DATA-053 | The repository must have exactly one Alembic head. |
| REQ-DATA-054 | `alembic/env.py` must import every SQLAlchemy model. |
| REQ-DATA-055 | Alembic must use `DATABASE_URL` when it is set, and `[database]` otherwise. |
| REQ-DATA-056 | A database password that contains `%` must work in Alembic. |
| REQ-DATA-057 | A downgrade below `3ae9e0afdc49` must fail without a change. |
| REQ-DATA-058 | A second `alembic upgrade head` must succeed without a change. |
| REQ-DATA-059 | A revision that empties `import_queue_item` after `f4a5b6c7d8e9` must also clear `import_queue_bootstrap`. |
| REQ-DATA-060 | The startup promotion of `admin_emails` must not run again after its marker row exists. |
| REQ-DATA-061 | Tables, columns, types, nullability, and indexes in the ORM must match the migrated database. A column has a server default in the ORM only when it has one in the database. `tests/integration/test_model_migration_parity.py` examines this. |

## Tests

The default test suite must run without PostgreSQL. `pyproject.toml` ignores `tests/integration` and excludes the marker `postgresql`. The PostgreSQL suites run with `make integration-test` and need `MIRAMEDIA_TEST_DATABASE_URL`. The database name must contain `test` or `integration`. The suite in `tests/integration` and `tests/test_preference_cleanup_postgresql.py` use `DATABASE_URL` as a second choice and accept another name with `MIRAMEDIA_INTEGRATION_ALLOW_ANY_DATABASE=1` (`tests/integration/_db_url.py`). The other PostgreSQL tests use `tests/pg_disposable.py`, which has no override and skips the tests without `MIRAMEDIA_TEST_DATABASE_URL`.

| Topic | Files |
|---|---|
| Sessions, no database | `tests/test_database_session_release.py`, `tests/test_sweep_session_release.py`, `tests/test_streams_hls_session_release.py`, `tests/test_recommended_session_release.py`, `tests/test_title_delete_session_lifetime.py`, `tests/test_torrent_live_status_session.py` |
| Migration rules, no database | `tests/test_alembic_migration_url.py`, `tests/test_base_migration_downgrade.py`, `tests/test_import_queue_migration_guard.py`, `tests/test_specials_migration_guard.py`, `tests/test_feed_retry_migration.py`, `tests/test_seerr_action_migration.py`, `tests/test_sabnzbd_identity_migration.py`, `tests/test_admin_email_migration.py` |
| Migrations on PostgreSQL | `tests/integration/test_migrations.py`, `tests/test_oauth_provider_migration.py`, `tests/test_specials_migration_audit.py` |
| ORM and migration parity | `tests/integration/test_model_migration_parity.py` |
| Backup and restore | `tests/integration/test_recovery_roundtrip.py` |
| Constraints on PostgreSQL | `tests/integration/test_watchlist_models.py`, `tests/integration/test_indexer_query_result_seeders.py`, `tests/integration/test_encode_preview_concurrency.py` |

| ID | Requirement |
|---|---|
| REQ-DATA-070 | `make test` must pass without a PostgreSQL server. |
| REQ-DATA-071 | The PostgreSQL tests must refuse a database whose name contains neither `test` nor `integration`. Only the suite in `tests/integration` and `tests/test_preference_cleanup_postgresql.py` can have an exception, with `MIRAMEDIA_INTEGRATION_ALLOW_ANY_DATABASE=1`. |
| REQ-DATA-072 | The deletion of a user must delete the accounts, tokens, previews, lists, progress, watch states, and inbox of that user. The requests stay without the name. |

Gaps in the tests:

- No test deletes a user row that has an external identity on PostgreSQL.
- The parity test ignores index differences and does not compare column types.
- No test checks query plans on a large library, except the cost test for storage search.

## Known gaps

### Limits

- The complete upgrade is one transaction. No statement of it has a time limit, but a lock that takes more than 10 seconds stops it. The next start tries again.
- `DATABASE_URL` changes the target of Alembic but not of the app. If it differs from `[database]`, the migrations and the app use different databases.
- The initial revision creates `pg_stat_statements`. On an external server, the role needs the right to create that extension. This was not verified on an external server.
- With default values, one process can open 66 connections without the health check and the DBOS connections: 40 for requests, 20 for background work, 5 for logs, and 1 for events. A second process with the same values can exceed `max_connections=100`.
- `encode_job.file_id`, `media_file_inventory.file_id`, `arr_id_map.entity_uuid`, and the other soft references can point to deleted rows.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
