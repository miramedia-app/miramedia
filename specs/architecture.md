# Architecture

This spec describes the processes, modules, rules, and deployment of MiraMedia 1.2.0. The baseline is `main` at `0933aa11` plus the uncommitted working tree. Other specs own the behavior of each domain. This spec owns the parts that hold the domains together.

## Purpose and scope

MiraMedia is one FastAPI application that also serves its own web interface. It uses one PostgreSQL database and one or more media directories. The target is a home server or a small NAS.

This spec covers:

- System context, processes, and containers.
- The module map and the layer rule.
- The request lifecycle and the database session rule.
- Owned work, cancellation, and exceptions.
- Startup, shutdown, health checks, and the smoke stack.
- Docker and Synology deployment.

These topics have their own specs:

| Topic | Spec |
|---|---|
| Tables, migrations, and connection pools | [data model](data-model.md) |
| Scheduled and queued work | [background jobs](background-jobs.md) |
| Routes and payloads | [API](api.md) |
| Config keys and environment variables | [configuration](configuration.md) |
| Headers, trust boundaries, and rate limits | [security](security.md) |
| The web interface | [frontend](frontend.md) |
| Tests, CI, and releases | [quality and release](quality-and-release.md) |

## System context

```mermaid
flowchart LR
    browser["Browser"]
    player["Subtitle tools that use the Sonarr or Radarr shim"]
    proxy["Optional reverse proxy"]
    subgraph host["Docker host"]
        api["API process: FastAPI, SPA files, embedded scheduler"]
        sched["Optional scheduler process"]
        db[("PostgreSQL 17: app tables and dbos schema")]
        fs[("File system: media, downloads, images, config")]
    end
    ext["External services: metadata providers, indexers, download clients, subtitle providers, notification services, OpenID provider, media servers, GitHub"]
    peers["BitTorrent peers"]

    browser --> proxy --> api
    browser --> api
    player --> api
    api --> db
    sched --> db
    api --> fs
    sched --> fs
    api --> ext
    sched --> ext
    api <--> peers
```

The browser speaks HTTP to the API process only. The API process sends live updates to the browser with server-sent events. The API process and the scheduler process share state through PostgreSQL and the file system. They have no direct connection to each other.

## Processes and containers

### Processes

| Process | Start command | What it runs |
|---|---|---|
| API worker | `scripts/startup.sh` with role `api` (default) | Migrations before the first worker starts, HTTP routes, SPA files, event bridge, optional library watcher, optional native torrent client |
| Embedded scheduler | Part of one API worker | Task lanes, cron schedules, encode loop, encode preview loop, worker health |
| Dedicated scheduler | `scripts/startup.sh` with role `scheduler` | The same workers as the embedded scheduler, with no HTTP server |
| PostgreSQL | `postgres:17-alpine` image | Application tables and the `dbos` schema |

`MIRAMEDIA_WEB_WORKERS` sets the number of API workers. The default is 1. When there is more than one worker, a PostgreSQL advisory lock lets only one of them run the scheduler. `MIRAMEDIA_SCHEDULER_DISABLED=true` stops the embedded scheduler in every API worker. Use it with the dedicated scheduler. See [background jobs](background-jobs.md#leadership).

### Containers

| Service | Compose file | Image or target | Ports |
|---|---|---|---|
| API | `docker-compose.yaml` | `ghcr.io/miramedia-app/miramedia:latest` | 8000, 6881 TCP and UDP |
| Database | `docker-compose.yaml` | `postgres:17-alpine` | Not published |
| Scheduler | `docker-compose.yaml`, commented out | Same image as the API, command `scheduler` | None |
| Cloudflare solver | `docker-compose.yaml`, commented out | byparr | See the file |
| API and database for a NAS | `docker-compose.synology.yaml` | Same images | See [Synology](#synology) |
| Development API | `docker-compose.dev.yaml` | Target `app` with source mounts | 8001, 6891 TCP and UDP |
| Development web server | `docker-compose.dev.yaml` | Next.js development server | 5555 |
| Development database | `docker-compose.dev.yaml` | `postgres:17-alpine` | 5433 |
| Prowlarr, qBittorrent, Jackett for development | `docker-compose.dev.yaml`, optional profiles | Third-party images | 9696, 8090, 9117 |

### Image build

`Dockerfile` has these stages:

1. The frontend stage builds the static export with `BASE_PATH` as a build argument. It writes `.br` and `.gz` copies of files of 1024 bytes or more.
2. The base stage installs ffmpeg, the libtorrent system library, archive tools, and `gosu`. It creates the user `miramedia` with UID and GID 1000.
3. The dependency stage installs the locked Python packages without development packages.
4. The `app` target is the default image. It contains no browser.
5. The `app-cf` target adds Chromium, fonts, Xvfb, and D-Bus for the built-in Cloudflare bypass.

The build reads the version from `pyproject.toml` and stops if it cannot read it.

## Technology

| Part | Version | Source |
|---|---|---|
| Python | `>=3.13,<3.14` | `pyproject.toml` |
| FastAPI | 0.168.1 | `uv.lock` |
| Starlette | 1.10.0 | `uv.lock` |
| Uvicorn | 0.58.0 | `uv.lock` |
| Pydantic | 2.14.4 | `uv.lock` |
| SQLAlchemy | 2.1.10, async | `uv.lock` |
| asyncpg | 0.32.0 | `uv.lock` |
| psycopg | 3.3.10 | `uv.lock` |
| Alembic | 1.20.1 | `uv.lock` |
| DBOS | 3.8.0 | `uv.lock` |
| libtorrent | 2.1.3 | `uv.lock` |
| PostgreSQL | 17 | `docker-compose.yaml` |
| Node.js, build only | 24 | `Dockerfile` |
| pnpm, build only | 12.29.0 | `web/package.json` |
| Next.js | 16.5.2, static export | `web/package.json` |
| React | 19.3.1 | `web/package.json` |
| Tailwind CSS | 4 | `web/package.json` |
| TypeScript | 7 | `web/package.json` |

Python is fixed to 3.13 because the libtorrent package has wheels for CPython 3.13 only. A newer interpreter cannot install it.

`pyproject.toml` also holds the settings for Ruff, pytest, and ty. `alembic.ini` holds the migration script location and the migration loggers. It does not hold the database URL.

## Module map

### Directories

| Directory | Role | Owner spec |
|---|---|---|
| `miramedia/auth/` | Accounts, sessions, API tokens, and OpenID sign-in | [auth](domains/auth.md) |
| `miramedia/cloudflare/` | Cloudflare challenge bypass for indexer sites | [indexers](domains/indexers.md) |
| `miramedia/core/` | Health, feature flags, dashboard summary, image route, shared response models, security headers | This spec, [API](api.md), [security](security.md) |
| `miramedia/database/` | Engines, pools, sessions, and session helpers | [data model](data-model.md) |
| `miramedia/diagnostics/` | Status page data | [system](domains/system.md) |
| `miramedia/encode/` | Native encode queue, worker, and preview | [encode](domains/encode.md) |
| `miramedia/events/` | Live updates and the bridge between processes | [notifications and events](domains/notifications-and-events.md) |
| `miramedia/feeds/` | Release feed observation | [feeds](domains/feeds.md) |
| `miramedia/imports/` | Library scan, import queue, and import decisions | [imports](domains/imports.md) |
| `miramedia/indexers/` | Release search, site definitions, and scoring | [indexers](domains/indexers.md) |
| `miramedia/logs/` | Activity log storage and routes | [system](domains/system.md) |
| `miramedia/metadata/` | Metadata provider clients and images | [metadata](domains/metadata.md) |
| `miramedia/movies/` | Movies and movie files | [library](domains/library.md) |
| `miramedia/notifications/` | In-app and external notifications | [notifications and events](domains/notifications-and-events.md) |
| `miramedia/observability/` | Usage analytics | [system](domains/system.md) |
| `miramedia/ops/` | Operations summary | [system](domains/system.md) |
| `miramedia/playback/` | Watch state and playback | [streaming and playback](domains/streaming-and-playback.md) |
| `miramedia/prune/` | Library expiry and file deletion | [prune](domains/prune.md) |
| `miramedia/requests/` | Media requests | [requests](domains/requests.md) |
| `miramedia/scheduler_tasks/` | Bodies of the scheduled tasks | [background jobs](background-jobs.md) |
| `miramedia/settings/` | Runtime settings and overrides | [configuration](configuration.md) |
| `miramedia/shows/` | Shows, seasons, episodes, and episode files | [library](domains/library.md) |
| `miramedia/smoke/` | Database, config, administrator seed, and readiness check for the smoke stack | This spec |
| `miramedia/storage/` | Storage health summaries | [system](domains/system.md) |
| `miramedia/streams/` | Direct streams and HLS | [streaming and playback](domains/streaming-and-playback.md) |
| `miramedia/subtitles/` | Subtitle search and the Sonarr and Radarr shim | [subtitles](domains/subtitles.md) |
| `miramedia/torrents/` | Download clients and download state | [downloads](domains/downloads.md) |
| `miramedia/upcoming/` | Upcoming releases | [library](domains/library.md) |
| `miramedia/updates/` | Update check and application update | [system](domains/system.md) |
| `miramedia/viewing_sync/` | Viewing state comparison with media servers | [viewing sync](domains/viewing-sync.md) |
| `miramedia/watchlists/` | Watchlists | [watchlists](domains/watchlists.md) |

### Top-level files

| File | Role | Owner spec |
|---|---|---|
| `miramedia/background_services.py` | Builds domain services for background work | [background jobs](background-jobs.md) |
| `miramedia/config.py` | Config model and config sources | [configuration](configuration.md) |
| `miramedia/disk_scan.py` | Reads media directories | [imports](domains/imports.md) |
| `miramedia/disk_scan_cache.py` | Keeps disk scan results | [imports](domains/imports.md) |
| `miramedia/exceptions.py` | Shared exceptions and their HTTP responses | This spec |
| `miramedia/file_status.py` | File status rules | [library](domains/library.md) |
| `miramedia/filesystem_checks.py` | Directory checks at process start | [security](security.md) |
| `miramedia/library_watcher.py` | Optional loop that finds library changes and refreshes the stored media state | [imports](domains/imports.md) |
| `miramedia/logging.py` | Log setup and the database log handler | [system](domains/system.md) |
| `miramedia/main.py` | Application, middleware, routers, SPA files, and lifespan | This spec |
| `miramedia/media_filters.py` | List filters for media | [library](domains/library.md) |
| `miramedia/media_inventory.py` | File inventory read model | [library](domains/library.md) |
| `miramedia/media_mutation_lock.py` | Advisory lock for one title across processes | [library](domains/library.md) |
| `miramedia/media_paths.py` | Checks that a path is inside a library root | [library](domains/library.md) |
| `miramedia/media_preferences.py` | Removes disabled options from the preferences of a title | [library](domains/library.md) |
| `miramedia/media_service.py` | Shared base for the show and movie services | [library](domains/library.md) |
| `miramedia/media_state.py` | Stored download counters for titles | [library](domains/library.md) |
| `miramedia/media_status.py` | Media status values | [library](domains/library.md) |
| `miramedia/naming.py` | File and directory names | [library](domains/library.md) |
| `miramedia/naming_defaults.py` | Default name templates | [library](domains/library.md) |
| `miramedia/owned_tasks.py` | Waits for work that must finish | This spec |
| `miramedia/pagination.py` | Cursor encoding | This spec |
| `miramedia/rate_limit.py` | Request rate limits | [security](security.md) |
| `miramedia/recommended_discovery_cache.py` | Cache for recommended titles | [metadata](domains/metadata.md) |
| `miramedia/scheduler.py` | Task catalog and schedules | [background jobs](background-jobs.md) |
| `miramedia/scheduler_entrypoint.py` | Dedicated scheduler process | [background jobs](background-jobs.md) |
| `miramedia/scheduler_leadership.py` | Selects one scheduler leader | [background jobs](background-jobs.md) |
| `miramedia/scheduler_worker_health.py` | Health rows for scheduler workers | [background jobs](background-jobs.md) |
| `miramedia/search_text.py` | Text normalization for search | [library](domains/library.md) |
| `miramedia/settings_base.py` | Base class of the config sections. It reads no environment variable without the prefix. | [configuration](configuration.md) |
| `miramedia/startup.py` | Startup and shutdown steps | This spec |
| `miramedia/task_runtime.py` | DBOS runtime and the task decorator | [background jobs](background-jobs.md) |
| `miramedia/version.py` | Reads the application version from `pyproject.toml` | This spec |
| `miramedia/xml_safety.py` | Safe XML parsing | [security](security.md) |

## Layers and dependency direction

A routed domain has three layers:

1. The router reads the request, checks access, and calls the service.
2. The service holds the domain rules and calls repositories and external clients.
3. The repository holds the database statements.

| ID | Requirement |
|---|---|
| REQ-ARCH-001 | A repository or models module must not import a router or a service. |
| REQ-ARCH-002 | A service must not import a router. |
| REQ-ARCH-003 | `miramedia/main.py` must be the only module that mounts domain routers on the application. |
| REQ-ARCH-004 | `miramedia/scheduler.py` must import only config, the task runtime, and `miramedia/scheduler_tasks/` at module level. |
| REQ-ARCH-005 | `miramedia/task_runtime.py` must not import domain code at module level. |

Domain packages can call each other. The package graph has cycles, for example between `miramedia/shows/` and `miramedia/imports/`. The code breaks these cycles with imports inside functions and type-only imports. `miramedia/owned_tasks.py`, `miramedia/exceptions.py`, `miramedia/pagination.py`, `miramedia/version.py`, `miramedia/media_status.py`, `miramedia/search_text.py`, and `miramedia/xml_safety.py` import no other MiraMedia module.

`miramedia/pagination.py` encodes a cursor as URL-safe base64 JSON without padding. An invalid cursor decodes to no cursor.

## Request lifecycle

### Middleware order

A request passes these layers from the outside to the inside. The response passes them in the opposite order.

1. The server error handler of Starlette. For an unhandled error it uses `unhandled_error_handler` in `miramedia/main.py`, which adds the security headers.
2. Prometheus request metrics.
3. Security headers.
4. Request binding. It stores the request in a context variable and records the sign-in method.
5. Correlation ID, with the header `X-Correlation-ID`.
6. GZip for responses of 1000 bytes or more.
7. CORS, with the origins from `[misc] cors_urls`. It exposes `X-Total-Count`.
8. Proxy headers. It trusts only the hosts in `[misc] trusted_proxy_hosts`.
9. Redirect for a trailing slash on API paths. It sends 307 only if the path without the slash matches a real route.
10. `Server-Timing`, with the application time in milliseconds.
11. OpenID runtime. It holds one generation of the sign-in settings for the full request.
12. The exception handlers, and then the router.

### Dependencies and sessions

1. Route dependencies check the user, and then create the repositories and the service.
2. `get_session` in `miramedia/database/__init__.py` opens one session for the request.
3. The session commits after the response is sent and rolls back when the route raises. A repository can commit earlier. A final commit that fails cannot change the response.

Two cases use a second session. The check of an API token opens its own short session (`miramedia/auth/api_tokens.py`). The notification delivery report uses a session from the background pool.

| ID | Requirement |
|---|---|
| REQ-ARCH-006 | The route dependencies of one request must share one session from the request pool. The check of an API token is an exception and opens its own session from the same pool. |
| REQ-ARCH-007 | The session must commit after success and roll back after an error. The rollback does not undo work that the code committed earlier, for example through `release_session_before_external_io`. |
| REQ-ARCH-008 | Code must call `release_session_before_external_io` before slow external work, such as HTTP fan-out, an event stream, or a file response. The deletion of season files and some import tasks break this rule. |
| REQ-ARCH-009 | A background session must come from the background pool. Two startup steps are exceptions and use the request pool: the resume check of the native torrent client and the administrator promotion. The held connections of the leadership lock and the title lock come from the request engine. |
| REQ-ARCH-010 | One request must use one generation of the OpenID settings from start to end. The check that allows a password sign-in is an exception, because it reads the current settings and the current generation. |

`release_session_before_external_io` commits, closes the session, and returns its connection to the pool. The same session object opens a new transaction when the code uses it again. PostgreSQL closes a transaction that is idle for 300 seconds in the shipped compose file. See [data model](data-model.md) for pool sizes.

## Owned work and cancellation

Some work must finish even when its caller is cancelled. Examples are file deletion, a database rollback, password hashing, and shutdown steps. This work runs in its own asyncio task.

| Helper | Behavior |
|---|---|
| `settle_owned` | Waits until the task is done. Returns the first cancellation of the caller, if there was one. |
| `wait_owned` | Waits until the task is done. Returns its result, or raises the first cancellation of the caller again. A work error becomes the cause of that cancellation. |

| ID | Requirement |
|---|---|
| REQ-ARCH-011 | Work that must finish must run in its own task and use `wait_owned` or `settle_owned`. HLS transcodes, import queue hooks, the event bus, and search explanations break this rule. |
| REQ-ARCH-012 | The caller's original `CancelledError` must be raised again after the owned work settles. HLS transcodes, search explanations, and one prune path raise a new error, and some encode cleanup drops the cancellation. |
| REQ-ARCH-013 | Code must not call `Task.uncancel()`, because the cancel count belongs to asyncio and AnyIO scopes. `miramedia/streams/transcode.py` and `miramedia/indexers/explanation.py` break this rule. |
| REQ-ARCH-014 | Owned work that can hang must have its own deadline. The disk work of encodes and prune breaks this rule. |

## Exceptions

`register_exception_handlers` in `miramedia/exceptions.py` maps exceptions to HTTP responses. The body is `{"detail": "..."}`. The `MiraMediaError` base class has no handler of its own. An exception without a handler gives a plain text 500 from Starlette.

| Exception | Status |
|---|---|
| `BadRequestError` | 400 |
| `UnauthorizedError` | 401 |
| `ForbiddenError` | 403 |
| `NotFoundError` | 404 |
| `MediaAlreadyExistsError`, `MediaSkippedError`, `ConflictError` | 409 |
| Database integrity error or unique violation | 409, with a generic detail |
| `NoVideoFilesError`, `UnsafeTorrentTitleError`, `UnprocessableEntityError` | 422 |
| `InvalidConfigError` | 500 |
| `MiraMediaError` base class and other subclasses | 500, with plain text |
| `MetadataProviderUnavailableError` | 503 |

| ID | Requirement |
|---|---|
| REQ-ARCH-015 | A service must raise a domain exception, and the shared handlers must set the HTTP status. The sign-in runtime, the encode preview, the subtitle shim, and the metadata provider lookup break this rule. |
| REQ-ARCH-016 | A database constraint error that occurs before the response is sent must return 409 without the database message. |

## Startup and shutdown

### Container start

`scripts/startup.sh` does these steps for the `api` role:

1. Create the config directory. Copy the example config if no config exists, and generate a token secret.
2. As root, set the owner of the config directory. Set the owner of `/data` only if the user `miramedia` does not own it.
3. Run `alembic upgrade head`. A failure prints a fatal message and stops the container with exit code 1.
4. Prepare the browser environment if the image contains a browser. When the container starts as root, its processes run as the user `miramedia`.
5. Replace the shell with Uvicorn, as the user `miramedia`. Uvicorn runs with `--no-proxy-headers`, so `[misc] trusted_proxy_hosts` is the only rule for forwarded headers.

The `scheduler` role skips step 3 and replaces the shell with `miramedia/scheduler_entrypoint.py`. The script stops with exit code 1 for any other role.

### Application start

The import of `miramedia/main.py` sets up logging, loads the config, and runs the directory checks. The checks create the media, download, and image directories, and write test directories. They also test a hardlink from the download directory to the show directory. A failed hardlink writes a log message, and imports copy files instead.

The `lifespan` function then does these steps:

1. Set the thread pool size from `MIRAMEDIA_THREADPOOL_SIZE`. The default is 200.
2. Start the notification delivery health publisher.
3. Start persistence (see the next list).
4. Start the library watcher if `MIRAMEDIA_LIBRARY_WATCHER` is true.
5. Schedule the import queue warm-up, which runs after 10 seconds.
6. Start the native torrent client if `[torrents.native] enabled` is true.
7. Warm the Cloudflare bypass if it is enabled for startup.
8. Try to become the scheduler leader, unless `MIRAMEDIA_SCHEDULER_DISABLED` is true. The leader starts the scheduler workers.
9. Accept requests.

`start_persistence` in `miramedia/startup.py` does these steps:

1. Create the database engines.
2. Connect the activity log handler.
3. Create or upgrade the `dbos` schema.
4. Start the event bridge between processes.
5. Open some pool connections early.
6. Add the built-in indexer sites, delete orphaned downloads, load the saved settings, and clean stale title preferences.
7. Activate the sign-in settings and the notification providers, and subscribe to setting changes.
8. Set the log level to `DEBUG` if `[misc] development` is true.
9. Apply the list of administrator addresses.

| Failure | Result |
|---|---|
| Config or directory check | The process does not start |
| Migration | The container stops with exit code 1 |
| `dbos` schema | The application does not start |
| Settings load or activation | The application does not start |
| Event bridge | The process continues with local events only |
| Early pool connections | The process continues |
| Administrator promotion | The process continues and writes a log message |
| Native torrent client | The process continues and writes a log message |
| Hardlink test | Imports copy files |
| Scheduler leadership not acquired | The process serves the API only |

### Shutdown

The shutdown steps run in this order:

1. Notification delivery health.
2. Scheduler workers and the leadership lock.
3. HLS transcodes.
4. Settings subscriber.
5. Startup tasks that are not finished.
6. Native torrent client.
7. Download manager.
8. Cloudflare bypass.
9. Indexer HTTP client.
10. Metadata HTTP session.
11. Task client.
12. Event bridge.

| ID | Requirement |
|---|---|
| REQ-ARCH-017 | In the container, database migrations must finish before an API worker starts. The application itself does not check the revision at startup. |
| REQ-ARCH-018 | The scheduler role must not run migrations. |
| REQ-ARCH-019 | The application must not accept requests when persistence startup fails. |
| REQ-ARCH-020 | Shutdown must run after a failed startup, so that partial resources close. |
| REQ-ARCH-037 | The API and the scheduler must start when an OpenID provider does not answer or has a wrong configuration. They must apply the other stored settings and must load the provider later. [Auth](domains/auth.md) owns the rules. |
| REQ-ARCH-021 | Each asynchronous shutdown step must have a limit of 10 seconds. A step that fails or exceeds its limit must not stop the next step. The stop of DBOS inside the scheduler step is an exception, because it blocks the event loop and the limit cannot act. |
| REQ-ARCH-022 | A cancellation during shutdown must wait until all steps are done. |
| REQ-ARCH-023 | A scheduler worker failure must not stop the API. |

## Static web interface

The API process serves the static export from `FRONTEND_FILES_DIR`. The mount comes last, so API routes win. `MIRAMEDIA_DISABLE_FRONTEND_MOUNT` removes the mount.

Next.js exports one shell page for each dynamic route. The 404 handler connects a real path to that shell:

1. A path under `/sonarr/` or `/radarr/` gets a JSON 404.
2. A request for an RSC payload file of a show, movie, or watchlist page gets the payload file of the `_shell` route. The handler rejects a path that leaves the export directory.
3. A show, movie, or watchlist page path with an ID gets the `_shell` page. A season page gets the nested `_shell` page.
4. A missing asset, such as a path under `/_next/`, gets a real 404.
5. A path under `/api/` gets a 404.
6. All other paths get the root `index.html` with status 200.

| ID | Requirement |
|---|---|
| REQ-ARCH-024 | An RSC payload request must never receive HTML, because HTML causes a reload loop. |
| REQ-ARCH-025 | A missing hashed asset must return 404 and not `index.html`. |
| REQ-ARCH-026 | Files under `_next/static/` must have an immutable cache time of 31536000 seconds. |
| REQ-ARCH-027 | HTML pages and RSC payloads must have `Cache-Control: no-cache`. |
| REQ-ARCH-028 | The server must send the Brotli copy of a file when it exists and the client accepts it, and the GZip copy as second choice. This applies when the URL names the file. A directory URL and the shells and payloads from the 404 handler get GZip from the middleware instead. |

WOFF, WOFF2, ICO, and SVG files outside `_next/static/` have a cache time of 604800 seconds. Other icon files, for example PNG icons, get no cache header. An SVG file that the server sends as its Brotli or GZip copy does not get this header.

## URL prefix

`BASE_PATH` puts the application below a path, for example `/media`. Set it as a build argument, because the static export contains the prefix. Set it also as an environment variable, because FastAPI uses it as `root_path`. The published images have no prefix, so a prefix needs a local build. The procedure is in `web/content/docs/advanced-features/url-prefix.mdx`.

Route matching accepts a path with the prefix. The 404 handler and the trailing slash redirect do not remove the prefix. See [known gaps](#known-gaps).

## Health checks

| Path | Access | Content |
|---|---|---|
| `/api/v1/health` | Public | `status`, and one `ok` value each for database, migrations, and metadata cache |
| `/api/v1/health/details` | Administrator | Pool use, migration revisions, cache statistics, and version |

| ID | Requirement |
|---|---|
| REQ-ARCH-029 | `/api/v1/health` must return 200 while the process can answer, even when the database is down. |
| REQ-ARCH-030 | Each of the two health database queries must use its own connection and stop after 2 seconds. The second query runs only if the first succeeds, so the check can take 4 seconds. |
| REQ-ARCH-031 | `/api/v1/health` must not show versions, pool data, or error text. |

The container health check calls `/api/v1/health` on port 8000. It shows that the process answers. It does not show that the database works. Scheduler health is separate. See [background jobs](background-jobs.md#worker-health).

## Smoke stack

`scripts/smoke_stack.py` starts the real backend with the static export for browser tests. The helper code is in `miramedia/smoke/`.

1. Read the database URL from `MIRAMEDIA_SMOKE_DATABASE_URL` or `MIRAMEDIA_TEST_DATABASE_URL`.
2. Create a database with the prefix `miramedia_smoke_`.
3. Write a temporary config with external features off.
4. Run the migrations and create a random administrator.
5. Start Uvicorn with `--no-proxy-headers` on `127.0.0.1`, port 43219 by default, with the scheduler, event bridge, and library watcher off.
6. Wait for up to 120 seconds until the database reports healthy.
7. On exit, stop the server, drop the database, and delete the credentials and temporary files.

| ID | Requirement |
|---|---|
| REQ-ARCH-032 | The smoke stack must refuse a configured database URL when its database name does not contain `test`, `integration`, or `smoke`, in any letter case. |
| REQ-ARCH-033 | The smoke credentials file must be new and readable only by its owner. The code must create the file with the mode 0600 in one step. |
| REQ-ARCH-034 | The smoke stack must remove its database and credentials when it stops normally, or by a signal after the server starts. |

## Deployment

### Docker

- The API waits until the database is healthy.
- `/data` is one mount, so that hardlinks between downloads and the library work.
- The config is in `/app/config`, and the images are in `/app/images`.
- The containers use `no-new-privileges`.
- The compose health check runs every 10 seconds. The first 60 seconds are a start period.

With a dedicated scheduler, upgrade in this order:

1. Stop the scheduler.
2. Upgrade the API and wait until it is healthy.
3. Start the scheduler with the same version.

### Synology

`docker-compose.synology.yaml` runs as user `1000:65536` and mounts `/volume1` paths. It uses `seccomp:unconfined`, because the old Docker version on Synology blocks the `clone3` system call, which stops Chromium. Its start period is 120 seconds. The guide is `web/content/docs/installation/synology.mdx`.

### Resource limits

| Limit | `docker-compose.yaml` | `docker-compose.synology.yaml` |
|---|---|---|
| API memory limit | 2 GB | 1200 MB |
| API memory reservation | 512 MB | 320 MB |
| Database memory limit | 1 GB | 256 MB |
| Database memory reservation | 256 MB | 96 MB |
| `shared_buffers` | 256 MB | 64 MB |
| `effective_cache_size` | 768 MB | 192 MB |
| `work_mem` | 16 MB | 4 MB |
| `max_connections` | 100 | 50 |
| Request pool, base plus overflow | 20 + 20 (default) | 10 + 5 |
| Background pool, base plus overflow | 10 + 10 (default) | 5 + 5 |
| Thread pool | 200 (default) | 128 |
| Interactive and background task lanes | 8 and 2 (default) | 8 and 2 |

| ID | Requirement |
|---|---|
| REQ-ARCH-035 | The NAS compose file must keep the API within 1200 MB and the database within 256 MB. |
| REQ-ARCH-036 | The database port must not be published in the shipped production compose files. |

## Sources

- Code: `miramedia/main.py`, `miramedia/startup.py`, `miramedia/core/`, `miramedia/exceptions.py`, `miramedia/owned_tasks.py`, `miramedia/pagination.py`, `miramedia/version.py`, `miramedia/smoke/`, `miramedia/database/__init__.py`.
- Build and deployment: `Dockerfile`, `docker-compose.yaml`, `docker-compose.dev.yaml`, `docker-compose.synology.yaml`, `scripts/startup.sh`, `scripts/smoke_stack.py`, `pyproject.toml`, `alembic.ini`, `web/next.config.ts`.
- Tests: `tests/test_startup_teardown.py`, `tests/test_startup_partial_failure.py`, `tests/test_spa_fallback_assets.py`, `tests/test_owned_tasks.py`, `tests/test_pagination.py`, `tests/test_health_db_timeout.py`, `tests/test_core_router_auth.py`, `tests/test_security_headers.py`, `tests/test_database_session_release.py`, `tests/test_smoke.py`, `tests/test_smoke_config.py`, `tests/test_smoke_stack_lifecycle.py`, `tests/test_smoke_support.py`, `tests/test_version.py`.
- User guides: `web/content/docs/installation/docker.mdx`, `web/content/docs/installation/synology.mdx`, `web/content/docs/advanced-features/performance.mdx`, `web/content/docs/contributing-to-miramedia/developer-guide.mdx`.

## Known gaps

Defects in code:

- The 404 handler in `miramedia/main.py` compares `request.url.path`, which keeps the URL prefix. With a prefix, an API 404 returns `index.html` with status 200, a detail page returns the root page, and a missing RSC payload returns 404 in place of the `_shell` payload. The trailing slash redirect has the same problem. This comes from code reading and a small FastAPI check, not from a full deployment.
- The 404 handler in `miramedia/main.py` also receives each `HTTPException` with status 404 from a route. It replaces the JSON detail with the plain text `Not Found`. `NotFoundError` is not affected.
- `miramedia/streams/transcode.py` and `miramedia/indexers/explanation.py` call `Task.uncancel()`, which breaks REQ-ARCH-013.
- `ShowService.delete_season_files` in `miramedia/shows/service.py` reads the show and then deletes the directory without a release of the session, which breaks REQ-ARCH-008. The import tasks in `miramedia/imports/tasks.py` have the same problem. See [background jobs](background-jobs.md#known-gaps).
- `miramedia/streams/transcode.py`, `miramedia/imports/queue_hooks.py`, `miramedia/events/bus.py`, and `miramedia/indexers/explanation.py` use their own shields and not `wait_owned`. This breaks REQ-ARCH-011.
- `miramedia/streams/transcode.py`, `miramedia/indexers/explanation.py`, and `_finish_run` in `miramedia/prune/service.py` raise a new `CancelledError`. Cleanup in `miramedia/encode/commit.py` and `miramedia/encode/service.py` drops a cancellation that arrives while another error is handled. This breaks REQ-ARCH-012.
- `password_login_enabled` in `miramedia/auth/runtime.py` does not use the generation that the request holds, which breaks REQ-ARCH-010. A settings change during a request can thus give a mixed result.
- `miramedia/auth/runtime.py`, `miramedia/encode/preview_service.py`, `miramedia/metadata/dependencies.py`, and files in `miramedia/subtitles/arr_shim/` raise HTTP exceptions outside a router, which breaks REQ-ARCH-015. Background tasks also call the metadata provider lookup.
- `miramedia/auth/router.py`, `miramedia/core/router.py`, and `miramedia/ops/router.py` run database statements without a repository.
- Each API worker with the native torrent client starts its own libtorrent session on the same port and resume directory (`miramedia/startup.py`). A dedicated scheduler can also create one through `save_native_resume_data_task`.
- The `PORT` variable changes the Uvicorn port in `scripts/startup.sh`, but the health checks in `Dockerfile` and `docker-compose.yaml` always use port 8000.
- `miramedia/startup.py` closes the download manager, the Cloudflare bypass, the indexer HTTP client, the metadata session, and the task client without a time limit. These calls are synchronous, so one that hangs stops the shutdown. `DBOS.destroy()` in `miramedia/task_runtime.py` is also synchronous and waits up to 10 seconds for each of its threads, which breaks REQ-ARCH-021.
- Encode recovery, encode jobs, and prune wait for owned disk work without a deadline, which breaks REQ-ARCH-014. See [background jobs](background-jobs.md#known-gaps).
- `scripts/smoke_stack.py` handles signals only after the server starts. A `SIGTERM` during the database creation, the migrations, or the administrator seed leaves the database and the credentials.

Stale text:

- A comment in `miramedia/main.py` omits five middleware layers and names the security headers as the outermost layer. Prometheus metrics are outside them.
- `web/content/docs/advanced-features/url-prefix.mdx` says that the container health check uses the prefix. `Dockerfile` calls the path without the prefix.
- `docker-compose.yaml` names `MIRAMEDIA_MEM_LIMIT` in a comment, but the limit is a fixed value.
- `.env.example` names `/metrics`. The code serves `/api/v1/metrics`.
- `scripts/startup.sh` warns that tasks run once for each API worker. The leadership lock prevents this.
- `Dockerfile` and `web/content/docs/contributing-to-miramedia/developer-guide.mdx` describe a generated documentation folder that the build no longer writes.

Missing tests:

- No test of the SPA fallback uses a URL prefix. `tests/test_spa_fallback_assets.py` uses an empty prefix.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-ARCH-01 | Add a disaster recovery workflow: stop, dump, and restore to empty volumes, a recovery report without secrets, command templates, and a restore test on a disposable database. A revision mismatch stops the restore. Media files are not included. | Candidate | Design 321 (local plan) |
| FUT-ARCH-02 | Support a Python version after 3.13 when libtorrent publishes wheels for it and CI tests it. | Candidate | `pyproject.toml` |
| FUT-ARCH-03 | Pin the image tags for reproducible installations. | Candidate | Plan 384 (local plan) |
| FUT-ARCH-04 | Require sign-in for `/openapi.json`. | Candidate | Plan 481 (local plan) |
| FUT-ARCH-05 | Move HTTP exceptions out of the services and into the router layer. | Candidate | Plans 415 and 552 (local plans) |
| FUT-ARCH-06 | Remove the URL prefix before the 404 handler and the trailing slash redirect compare paths, and add a test with a prefix. | Proposal | Known gap in this spec |
| FUT-ARCH-07 | Keep the detail of a 404 that a route raises on purpose. | Proposal | Known gap in this spec |
| FUT-ARCH-08 | Let only one process own the native torrent session. | Proposal | Known gap in this spec |

Open questions:

- Does disaster recovery need a command, or is a tested guide sufficient?
- Must the recovery guide include file system snapshots?
- Which process must own the native torrent session when a dedicated scheduler runs?
