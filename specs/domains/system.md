# System

| | |
|---|---|
| Status | Shipped. The Status page, logs, update checks, and metrics ship. Storage health is read-only. Scheduled missing-file detection and repairs do not exist. |
| Code | `miramedia/diagnostics/`, `miramedia/storage/`, `miramedia/ops/`, `miramedia/logs/`, `miramedia/logging.py`, `miramedia/observability/`, `miramedia/updates/`, `web/src/app/(dashboard)/dashboard/system/status/`, `web/src/app/(dashboard)/dashboard/system/logs/` |
| API prefix | `/api/v1/diagnostics`, `/api/v1/ops`, `/api/v1/system/logs`, `/api/v1/system/updates`, `/api/v1/system/version`, `/api/v1/analytics` |
| Baseline | Version 1.2.0 |

## Purpose

This domain shows a superuser the condition of the installation. The Status page reports storage, the database, scheduled tasks, notification delivery, and encodes. The Logs page reads the application log from the database.

The domain also checks GitHub for a newer release and tells the superuser. It never installs an update. Browser performance reports and Prometheus metrics give data to an external monitoring system.

## Scope and ownership

This domain owns:

- The seven diagnostics routes and the Status page.
- The storage health rules: file states, library probes, volume usage, and storage search (`miramedia/storage/`).
- The `activity_log` table, its database handler, its routes, and the Logs page.
- The process logging setup (`miramedia/logging.py`).
- The update check, the version route, and the update banner.
- The operations summary, the browser performance routes, and the metrics route.

`miramedia/diagnostics/` composes reports. It does not own the rules behind them:

| Report | Rule owner |
|---|---|
| Storage | `miramedia/storage/` in this spec. `miramedia/storage/` must not import `miramedia/diagnostics/`. |
| Encode | `miramedia/encode/`. Diagnostics returns the encode status without a change. See [encode](encode.md). |
| Worker health | The scheduler lifecycle. See [background jobs](../background-jobs.md). |
| Notification delivery rows | See [notifications and events](notifications-and-events.md). |

This domain does not own:

- Settings routes under `/api/v1/system/settings`. See [configuration](../configuration.md).
- The blocked release list and its routes. See [downloads](downloads.md).
- The ignored import list and its routes. See [imports](imports.md).
- The Diagnose route and its decision rules. See [indexers](indexers.md) and [downloads](downloads.md).
- The integrity audit that computes and compares checksums. See [library](library.md).
- User and token administration under System, Users. See [auth](auth.md).

## Concepts

| Term | Meaning |
|---|---|
| Health state | One of the stored-data states of an imported file row: healthy, unknown, corrupt, orphaned, or pending. |
| Displayed state | The health state after a check of the disk. It adds missing and inaccessible. |
| Probe | A check that a configured library root exists, is a directory, and is readable. |
| Volume | One path in the disk usage list. |
| Settings revision | The number of the last committed settings change. |
| Activity log | The rows in `activity_log`. |
| Correlation ID | An ID that joins the log rows of one request. |
| Release check | A read of the GitHub releases of one repository. |

## Data model

### `activity_log`

Model: `miramedia/logs/models.py`.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row ID | Primary key |
| `timestamp` | Timestamp with time zone | Time of the record | Not null. Default `now()`. |
| `level` | String, 10 | Python level name | Not null |
| `module` | String, 255 | Logger name | Not null |
| `message` | Text | The message, with the traceback when the record has one | Not null |
| `correlation_id` | String, 36 | Request correlation ID | Nullable |
| `extra` | JSONB | Reserved for structured data. The handler never writes it. | Nullable |

Indexes: `ix_activity_log_timestamp`, `ix_activity_log_level`, and `ix_activity_log_module`.

A row has no state changes. The handler creates it. A clear action or the retention task deletes it.

### Data that this domain reads

This domain owns no other table. The reports read these sources:

| Report | Source |
|---|---|
| Storage | Episode file and movie file rows, joined with titles. See [library](library.md). |
| Database | `pg_stat_activity`, `pg_stat_user_tables`, and PostgreSQL server functions |
| Scheduler | `dbos.workflow_schedules`, `dbos.workflow_status`, and the worker health table |
| Notifications | `notification_delivery_health` and the revision in `system_config_override` |
| Operations summary | `pg_stat_statements` |

### Storage file states

SQL computes the health state from the file row. The first matching rule wins.

| State | Rule | How it changes |
|---|---|---|
| Corrupt | The row is imported and its error starts with `sha1 mismatch` | The integrity audit or a new import changes the row |
| Unknown | The row is imported and has no checksum | The integrity audit writes a checksum |
| Healthy | The row is imported and has a checksum | The integrity audit finds a different checksum |
| Orphaned | The row has no torrent and its import status is `failed_io` or `failed_no_match` | A retry, a new download, or a delete |
| Pending | Every other row | An import ends |

The disk check then changes the state for display only. It never writes to the row.

| Displayed state | Rule |
|---|---|
| Inaccessible | The library root failed its probe |
| Missing | The root is readable, no video file was found, and the health state is healthy, unknown, or corrupt |
| The health state | Every other case |

## Behavior

### Read storage health

1. The service reads the counts for each health state with SQL.
2. The service releases the database session.
3. Worker threads probe each configured library root and read the disk usage of each volume.
4. The response joins the counts, the probes, the volumes, and the integrity audit settings.

The probes cover the default show root, the default movie root, and each named library. A probe reports one of these errors: `unset_name`, `missing`, `not_a_directory`, or `permission`.

The volumes are the default show root, the default movie root, the downloads directory, the image directory, the incomplete downloads directory when it is set, and each named library. When a path does not exist, the service uses the nearest parent that exists.

| ID | Requirement |
|---|---|
| REQ-SYS-001 | The summary must not walk media directories and must not compute a checksum. |
| REQ-SYS-002 | The service must release the database session before it reads the disk. |
| REQ-SYS-003 | Disk calls must run in worker threads, not on the event loop. |
| REQ-SYS-004 | The `missing` count must be null. The summary does not know the number of missing files. |
| REQ-SYS-005 | The summary must list library names that shows or movies use and that the config does not have for that media type. A title without files counts too. |
| REQ-SYS-006 | An error on one volume or one library must appear on that item. The other items must still have results. Exception: when the existence check of a volume path raises an error, such as permission denied or a stale network mount, the whole summary request fails. |
| REQ-SYS-007 | The service must log a warning when the summary takes more than 2 seconds. The time includes the SQL queries and the probes. |
| REQ-SYS-008 | Storage health must not repair, move, or delete a file. |

### Search storage files

The file list has a filter for state, a filter for media type, and a text search. The search removes outer white space and ignores case. It compares the text with the title and with the episode label, for example `s01e02`. The characters `%` and `_` have no special meaning.

| ID | Requirement |
|---|---|
| REQ-SYS-010 | A page must have 1 to 100 rows. The default is 50. |
| REQ-SYS-011 | The search text must have at most 200 characters and must not contain a NUL character. Other values must return 422. |
| REQ-SYS-012 | The order must be corrupt, orphaned, pending, unknown, healthy, then file ID, then media type. |
| REQ-SYS-013 | One SQL statement must return the file IDs of the page and the total. More statements then read the details of these files. |
| REQ-SYS-014 | The response must have `next_offset`. It must be null on the last page. |
| REQ-SYS-015 | The state filter must accept only `corrupt`, `unknown`, `orphaned`, `pending`, and `healthy`. The displayed states missing and inaccessible are not filters. |
| REQ-SYS-016 | The service must resolve file paths for the rows of the page only. |
| REQ-SYS-017 | A detail request for an unknown file must return 404. |

### Read the database report

The report shows the configured host, port, database name, and user. It also shows the server version, the database size, the start time, connections by state, the connection limit, two connection pools, and the 15 largest tables in the `public` schema. Row counts are PostgreSQL estimates.

| ID | Requirement |
|---|---|
| REQ-SYS-020 | The report must not contain the database password. |
| REQ-SYS-021 | Each query must fail alone. A failed query must give an empty or null value, and the route must return 200. |
| REQ-SYS-022 | The report must show the `request` pool and the `background` pool separately. |

### Read the scheduler report

The report lists the scheduled tasks with their cron expressions, the queue lane, and the queue counts. It also shows the state of the `tasks`, `encode`, and `preview` workers.

A queue count includes work that waits or is delayed. A scheduled run counts for its lane, not for its task name.

Worker states are `healthy`, `starting`, `stopped`, `failed`, `stale`, and `unknown`. The [background jobs](../background-jobs.md) spec defines the heartbeat and the table.

| ID | Requirement |
|---|---|
| REQ-SYS-030 | The report must list only tasks that the task catalog contains. |
| REQ-SYS-031 | A failed queue query must give null counts, not zero. |
| REQ-SYS-032 | A failed read of the stored schedules must set `schedules_loaded` to false. |
| REQ-SYS-033 | A `starting` or `running` worker must show as `stale` when its last heartbeat is older than 45 seconds. A `stopped` or `failed` worker must keep its state. |
| REQ-SYS-034 | An empty worker table must set `published` to false. A failed read must set the status to `unknown`. |

### Read the notification delivery report

1. One SQL statement reads the database clock, the committed settings revision, and the health rows.
2. The service compares the revision with the revision of this process and with the revision of its provider snapshot.
3. The service checks both values again after the read. A change during the read gives the status `unknown`.

| Delivery state | Rule |
|---|---|
| `unknown` | The provider is disabled, has no valid row, or this process does not run the committed settings |
| `stale` | The row has another settings revision, or a success is older than 900 seconds |
| `failure` | The last attempt with the current settings failed, at any age |
| `success` | The last attempt with the current settings succeeded in the last 900 seconds |

| ID | Requirement |
|---|---|
| REQ-SYS-040 | The report must show the four provider IDs and the suppression state separately. |
| REQ-SYS-041 | A failure with the current settings revision must stay `failure`, at any age. |
| REQ-SYS-042 | The error class must appear only for the `failure` state. |
| REQ-SYS-043 | When the settings revision of this process or of its provider snapshot is not the committed revision, `reader_aligned` must be false and every provider must be `unknown`. Exception: a change during the read gives null details (REQ-SYS-044). |
| REQ-SYS-044 | A failed read must return status `unknown` with null details. It must not show a healthy provider. |
| REQ-SYS-045 | `native_inbox_records_external_delivery` must be false. The inbox does not prove an external delivery. |

### Read the encode report

The route returns `EncodeService.status()`: the enabled and paused flags, the time window, the FFmpeg check, the backend, the queue counts, the running jobs, the last five failures, and the reclaimed bytes. The [encode](encode.md) spec defines each value.

| ID | Requirement |
|---|---|
| REQ-SYS-050 | The route must return the encode queue snapshot and must not add its own encode rules. |

### Manage blocked releases and ignored imports

Two tabs of the Status page use routes of other domains.

- **Blocked Releases** lists info hashes that MiraMedia must not download again. The reasons are `user_blocked`, `no_meaningful_video`, and `no_video_files`. A superuser can unblock one release after a confirmation.
- **Ignored Imports** lists files and folders that import discovery skips. A superuser can stop ignoring one item.

| ID | Requirement |
|---|---|
| REQ-SYS-055 | An unblock must only remove the block. It must not start a search or a download. |
| REQ-SYS-056 | A stop-ignoring action must only remove the entry. It must not start a scan. |

### Diagnose an acquisition

Diagnose explains why the automatic search accepts or rejects releases for a movie, a season, or an episode. It is a control in the Search dialog of a title, not a tab of the Status page. It calls `POST /api/v1/torrents/acquisition-explanations`.

For the user, Diagnose has these limits:

- A superuser with a browser session can use it. An API token cannot.
- One user can run one diagnosis at a time in each process. A second run returns 429.
- A run has a limit of 180 seconds.
- The result has at most 50 candidates.
- It runs a real indexer search. It does not start a download.
- It is not available for specials, for a selection of several items, or for a custom search text.

The [indexers](indexers.md) and [downloads](downloads.md) specs own the requirements.

### Write the activity log

1. `DatabaseLogHandler` accepts records from loggers under `miramedia`. It also accepts subtitle library records, because a filter first renames them (REQ-SYS-089).
2. The handler puts each record in a bounded memory queue. It does not block the caller.
3. A daemon thread writes the queue each second, with at most 1,000 records in one batch.
4. The thread uses its own small synchronous connection pool.

| ID | Requirement |
|---|---|
| REQ-SYS-060 | The handler must store only records from `miramedia` loggers and the renamed records of the subtitle library. |
| REQ-SYS-061 | A full queue must drop new records. After the queue has room again, the handler must add one warning with the number of dropped records. |
| REQ-SYS-062 | A logging error must not reach the code that wrote the record. |
| REQ-SYS-063 | The handler must keep its records in memory until the database accepts them. During an outage it holds the current batch and the queue, and it writes one warning for the outage. The first successful write must contain the waiting records. |
| REQ-SYS-064 | Shutdown must stop the thread and write the remaining records, with a limit of 5 seconds for each of the two steps. Exception: the second step checks its limit only between batches, so one slow write can exceed it. |
| REQ-SYS-065 | The handler must store records at `INFO` and higher. A higher root level from `MIRAMEDIA_LOG_LEVEL` removes the lower records first. It must store `DEBUG` only when `[misc] development` was true at startup. |
| REQ-SYS-117 | A repeated write of a batch must not store a record two times. The record ID decides. |
| REQ-SYS-118 | When the database refuses a record because of its content, the handler must write the records of the batch one at a time. It must drop only the refused records and must report their number. |

### Read, export, and clear the logs

| ID | Requirement |
|---|---|
| REQ-SYS-070 | The list must return the newest rows first, with a total and 1 to 200 rows for each page. The default is 50. |
| REQ-SYS-071 | The `level` filter must match one exact level and must ignore case. |
| REQ-SYS-072 | The `module` and `search` filters must match a part of the module name and a part of the message, and must ignore case. Exception: the characters `%` and `_` act as wildcards. |
| REQ-SYS-073 | The `start` and `end` filters must include their limits. |
| REQ-SYS-074 | The export must accept the same filters as the list. It must stream one JSON object for each line and stop at 100,000 rows. |
| REQ-SYS-075 | The export file name must be `miramedia-logs-<UTC time>.ndjson`. |
| REQ-SYS-076 | A clear action must drain the memory queue of its process and then delete every row. The current filters must not limit it. |
| REQ-SYS-077 | A clear action must write one log record with the number of deleted rows. |

### Keep the logs for a limited time

| ID | Requirement |
|---|---|
| REQ-SYS-080 | `cleanup_old_logs_task` must delete rows older than `[misc] log_retention_days` each day at 03:00 UTC. A value of 0 or less must keep all rows. |

The task does not change the log file. The log file has its own rotation.

### Set up process logging

| Output | Format | Limit |
|---|---|---|
| Console | Text | None in the application |
| File at `MIRAMEDIA_LOG_FILE` | JSON lines | 10 MB for each file, 5 old files |
| `activity_log` | Rows | `[misc] log_retention_days` |

| ID | Requirement |
|---|---|
| REQ-SYS-085 | `MIRAMEDIA_LOG_LEVEL` must set the root log level at startup. |
| REQ-SYS-086 | `[misc] development` must set the root level to `DEBUG` when the API process starts. It must never make the log less detailed. Exception: the dedicated scheduler process does not apply this key. |
| REQ-SYS-087 | The setup must limit these libraries to `WARNING`: `urllib3`, `requests`, `transmission_rpc`, `qbittorrentapi`, `dbos`, `websockets`, and `httpcore2`. It must limit `nodriver` to `INFO`. Exception: in the process that runs the task runtime, DBOS sets its own logger to `INFO` again. |
| REQ-SYS-088 | Each request record must carry the correlation ID of its request. Exception: the record keeps only the first 32 characters. An ID with dashes from the `X-Correlation-ID` header of the client has 36 characters, so the record does not have the full ID. |
| REQ-SYS-089 | Subtitle library records must appear under `miramedia.subtitles.subliminal`, so that they reach the activity log. Exception: the filter drops score records, some provider messages at `INFO` or lower, and Gestdown messages about an unknown show. |
| REQ-SYS-116 | The console and the log file must pass the messages of the `httpx2`, `urllib3`, and `uvicorn` loggers through `UrlRedactionFilter`. The filter must remove the user information of a URL and must replace the query string with `?[redacted]`. It must work at each log level, and no setting turns it off. The host, the path, and the status stay. |

### Check for updates

1. The service returns the cached result when it is fresh.
2. The service reads the 20 newest releases from `https://api.github.com/repos/<repo>/releases`.
3. The service takes the first release that is not a draft. It skips a prerelease unless `[updates] include_prereleases` is true.
4. The service compares the release tag with the running version by semantic version rules. If neither is a semantic version, it compares them as text with numbers and can report an update.

| ID | Requirement |
|---|---|
| REQ-SYS-090 | MiraMedia must not install an update, start a container, or use the Docker socket. |
| REQ-SYS-091 | With `[updates] enabled = false`, the service must not call GitHub. |
| REQ-SYS-092 | A release result must stay in the cache for the value that `[updates] cache_ttl_seconds` had when the service was built. A check that fails or finds no suitable release must stay in the cache for 600 seconds. |
| REQ-SYS-093 | A manual check must ignore and clear the cache. Exception: a read with `force=true` and the scheduled check ignore the cache but do not clear it. When such a check fails, the old result stays in the cache for the rest of its lifetime. |
| REQ-SYS-094 | A running version that is not a semantic version must not report an update when the release tag is a semantic version. |
| REQ-SYS-095 | An installation with `[misc] development = true` must not report an update. |
| REQ-SYS-096 | A GitHub error must not fail the request. The response must have no latest version. |
| REQ-SYS-097 | The request to GitHub must use the timeout from `[updates] request_timeout_seconds` and must ignore proxy variables. |
| REQ-SYS-098 | The scheduled task must send an external notification for an available update only when `[updates] notify_on_new_version` is true. |
| REQ-SYS-099 | The removed keys `allow_in_app_apply`, `docker_socket_path`, and `container_name` must cause a warning and must not stop startup. |

### Report the version

`GET /api/v1/system/version` returns the version from `pyproject.toml`, the configured image name, and the base path. `miramedia/version.py` reads the version.

| ID | Requirement |
|---|---|
| REQ-SYS-100 | Each verified user must be able to read the version. |
| REQ-SYS-101 | The version must come from `pyproject.toml`. An environment variable must not change it. |

### Read the operations summary

The route returns the 10 statements with the highest mean time from `pg_stat_statements`, and a status text for each connection pool.

| ID | Requirement |
|---|---|
| REQ-SYS-105 | The route must return an empty statement list when `pg_stat_statements` is not available. |

### Collect browser performance data

`web/src/components/web-vitals.tsx` sends one report for each metric: CLS, FCP, INP, LCP, and TTFB. The server records it in a Prometheus histogram with the rating as a label. It does not store the report in the database.

| ID | Requirement |
|---|---|
| REQ-SYS-110 | The report route must accept only CLS, FCP, FID, INP, LCP, and TTFB, with a value from 0 to 1,000,000,000. |
| REQ-SYS-111 | The report route must limit each client address. The default is 60 accepted reports. A report over the limit must return 429. The count of an address starts again only after 60 seconds without an accepted report. |
| REQ-SYS-112 | The two analytics routes must not appear in the OpenAPI document. |
| REQ-SYS-113 | The budgets route must return the good and poor limits: LCP 2,500 and 4,000 ms, INP 200 and 500 ms, CLS 0.1 and 0.25, TTFB 800 and 1,800 ms. |

### Expose Prometheus metrics

`miramedia/main.py` mounts `/api/v1/metrics`. HTTP metrics do not include the two health routes, the metrics route, and `/api/v1/events/stream`.

| ID | Requirement |
|---|---|
| REQ-SYS-115 | The metrics route must need a superuser unless `[misc] metrics_public` was true in the config file or the environment at startup. A value from the runtime settings has no effect, also not after a restart. |

## API

"Superuser" is `current_superuser`. "User" is `current_active_user`, an active and verified user. No route in this table declares a token scope, so an API token receives 403. See [auth](auth.md).

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/diagnostics/storage` | superuser | Storage summary |
| GET | `/api/v1/diagnostics/storage/files` | superuser | File list. Parameters: `offset`, `limit`, `state`, `media_type`, `q`. |
| GET | `/api/v1/diagnostics/storage/files/{media_type}/{file_id}` | superuser | One file. `media_type` is `show` or `movie`. |
| GET | `/api/v1/diagnostics/database` | superuser | Database report |
| GET | `/api/v1/diagnostics/scheduler` | superuser | Scheduled tasks, queues, and worker health |
| GET | `/api/v1/diagnostics/notifications` | superuser | Delivery state of the external providers |
| GET | `/api/v1/diagnostics/encode` | superuser | Encode queue snapshot |
| GET | `/api/v1/ops/summary` | superuser | Slow statements and pool status |
| GET | `/api/v1/system/logs` | superuser | Log list. Parameters: `offset`, `limit`, `level`, `module`, `search`, `start`, `end`. |
| DELETE | `/api/v1/system/logs` | superuser | Delete all log rows. Returns 204. |
| GET | `/api/v1/system/logs/export` | superuser | NDJSON export. The same filters without `offset` and `limit`. |
| GET | `/api/v1/system/updates` | superuser | Update state. Parameter: `force`, default false. |
| POST | `/api/v1/system/updates/check` | superuser | Clear the cache and check now |
| GET | `/api/v1/system/version` | user | Version, image, and base path |
| POST | `/api/v1/analytics/vitals` | public | Browser performance report. Returns 204. Hidden from OpenAPI. |
| GET | `/api/v1/analytics/budgets` | public | Performance limits. Hidden from OpenAPI. |
| GET | `/api/v1/metrics` | superuser, or public with `[misc] metrics_public` | Prometheus metrics. Hidden from OpenAPI. |

The [API](../api.md) spec has the shared error format.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `cleanup_old_logs_task` | `background` | `0 3 * * *` | Delete old log rows | It deletes by age. A second run finds no more rows. |
| `check_for_updates_task` | `background` | From `[updates] check_interval_hours`. See [background jobs](../background-jobs.md). | Refresh the update result and send the optional notification | It reads GitHub and replaces the cache. A second notification in 900 seconds in one process is suppressed. |

A value of 0 or less for N becomes 1. A settings change rewrites the schedule.

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[updates] enabled` | `true` | Turn on update checks |
| `[updates] repo` | `"miramedia-app/miramedia"` | GitHub repository to read |
| `[updates] check_interval_hours` | `24` | Hours between scheduled checks |
| `[updates] include_prereleases` | `false` | Include prereleases |
| `[updates] cache_ttl_seconds` | `3600` | Cache time of a release result. A change needs a restart. |
| `[updates] request_timeout_seconds` | `10` | GitHub request timeout |
| `[updates] image_repository` | `"ghcr.io/miramedia-app/miramedia"` | Image name in the version response |
| `[updates] image_tag` | `"latest"` | Image tag in the version response |
| `[updates] notify_on_new_version` | `false` | Send an external notification for a new version |
| `[misc] log_retention_days` | `30` | Age in days at which log rows are deleted. 0 or less keeps all rows. |
| `[misc] development` | `false` | Debug logging at startup, and no update reports |
| `[misc] metrics_public` | `false` | Open the metrics route. The process reads the config file and the environment at startup. A runtime override has no effect. |

Environment variables. The process reads them at start.

| Variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_LOG_LEVEL` | `INFO` | Root log level |
| `MIRAMEDIA_LOG_FILE` | `/app/config/miramedia.log` | Log file path |
| `MIRAMEDIA_LOG_QUEUE_MAX` | `20000` | Size of the log queue |
| `MIRAMEDIA_LOG_POOL_SIZE` | `5` | Database connections of the log handler |
| `MIRAMEDIA_VITALS_RATE_LIMIT_PER_MIN` | `60` | Browser report limit for each client address. See REQ-SYS-111 for the time window. |
| `BASE_PATH` | Empty | Base path in the version response |

The [configuration](../configuration.md) spec owns the config file and the other `[misc]` keys.

## User interface

### Status

Route: `/dashboard/system/status` (`web/src/app/(dashboard)/dashboard/system/status/page.tsx`). The `tab` URL parameter selects a tab. Storage is the default. A user who is not a superuser sees "Admin access required" and a button to the dashboard.

| Tab | `tab` value | Refresh |
|---|---|---|
| Storage | `storage` | On open |
| Database | `database` | On open |
| Scheduled Tasks | `scheduler` | Each 15 seconds |
| Notifications | `notifications` | Each 5 seconds |
| Encodes | `encode` | Each 5 seconds while a job runs, else each 60 seconds |
| Blocked Releases | `blocked` | On open and after an action |
| Ignored Imports | `ignored` | On open and after an action |

- A tab reads its data only while it is active.
- The Storage tab has volume cards, library badges, state cards that act as filters, a search, and a file list. The URL keeps the search, the filters, the page, and the open file.
- The file detail is read-only. It links to the title and to the Imports page.
- A failed read shows an error. It does not show zero files or a healthy state.
- The Notifications tab hides its old report after a failed refresh.

`/dashboard/system` redirects to `/dashboard/system/users`.

### Logs

Route: `/dashboard/system/logs` (`web/src/app/(dashboard)/dashboard/system/logs/page.tsx`).

- The page has a text search, a level filter, a module filter, and a group by level or module.
- The URL keeps the filters and the page position.
- **Tail** reads the list each 3 seconds. **Refresh** reads it once.
- **Export** downloads the rows that match the current filters.
- **Clear** asks for a confirmation and then deletes all rows.
- The module filter offers only the modules on the current page.
- The page has no time filter. The API has one.

### Updates

- A superuser sees a banner in the sidebar when an update is available. The browser stores a dismissal for each version under `mm.update.dismissed`.
- System, Settings, Updates shows the current version, the latest version, the release notes link, a **Check now** button, and the host command `docker compose pull && docker compose up -d`.
- The sidebar shows the running version to every user. It shows the frontend build version when the request fails.

`web/src/components/system/` has only the score preview of the Settings page. The [indexers](indexers.md) spec owns the scores.

## Failure handling and invariants

- A report must show the difference between "zero" and "not known". Counts and states are null or `unknown` after a failed read.
- The diagnostics routes do not repair data. The encode report has one exception: the first read can create the row that holds the encode queue state.
- A slow disk delays only the storage request. It holds no database connection.
- During a database outage the log records wait in memory. When the queue is full, the activity log loses new records. The console and the log file still have them.
- A crash loses the log records that are still in the memory queue.
- Update results are in memory. Each process has its own cache, and a restart clears it.
- A GitHub failure never blocks startup and never changes the running version.

## Security

- The Status, Logs, and Updates routes need a superuser. The version route needs a verified user.
- The database report shows the host and the user name. It never shows the password.
- The notification report shows an exception class. It never shows a message, a recipient, or an exception text.
- The storage report needs a superuser.
- The two analytics routes are public, because the login page also sends reports. The route limits the names, the sizes, and the rate.
- Treat a log export as private.
- The update check sends the client name `MiraMedia-UpdateChecker/1.0` to GitHub. It sends no installation ID.

See [security](../security.md) for headers, sessions, and secrets.

## Tests

| Topic | Files |
|---|---|
| Diagnostics routes and collectors | `tests/test_diagnostics_api.py`, `tests/test_diagnostics_collectors.py` |
| Notification delivery report | `tests/test_notification_delivery_diagnostics.py`, `web/src/app/(dashboard)/dashboard/system/status/notifications-panel.test.tsx` |
| Worker health | `tests/integration/test_scheduler_worker_health.py` |
| Storage states, probes, and service | `tests/test_storage_health_states.py`, `tests/test_storage_health_probe.py`, `tests/test_storage_health_repository.py`, `tests/test_storage_health_service.py`, `tests/test_storage_health_characterization.py` |
| Storage search | `tests/test_storage_search.py`, `tests/integration/test_storage_search_parity.py`, `tests/integration/test_storage_search_cost.py`, `web/src/app/(dashboard)/dashboard/system/status/storage-search.test.tsx` |
| Status page | `web/src/app/(dashboard)/dashboard/system/status/status.test.tsx`, `web/e2e/system-nav.spec.ts` |
| Log handler and log safety | `tests/test_log_handler_shutdown.py`, `tests/test_log_url_redaction.py`, `tests/test_indexer_log_redaction.py`, `tests/test_auth_logging.py` |
| Logs page | `web/src/app/(dashboard)/dashboard/system/logs/log-search-navigation.test.tsx` |
| Updates and version | `tests/test_updates_service.py`, `tests/test_updates_router.py`, `tests/test_updates_semver.py`, `tests/test_updates_legacy_config.py`, `tests/test_version.py` |

This review found no tests for these parts:

- The log routes, the log filters, the export limit, and the clear action.
- The operations summary.
- The analytics routes and their rate limit.
- The update banner.

## Known gaps

Limits:

- The Status page does not count missing files. A missing file shows only in a list row or in a detail.
- The integrity audit is off by default. Without it, imported files without a checksum stay unknown.
- Update results and log queues are separate for each process.
- A clear action does not drain the log queue of another process. Old records of that process can appear after the clear.
- The operations summary and the budgets route have no user interface.
- The browser sends five metrics. The server also accepts FID.

Defects:

- `miramedia/scheduler.py`: an interval that is not 1, 2, 3, 4, 6, 8, 12, 24, or 168 hours gives uneven gaps. The pattern starts again each day or each month. A run that the application misses during downtime does not run later.
- `web/src/app/(dashboard)/dashboard/system/settings/tabs/updates-tab.tsx`: after a failed or disabled check, the tab still says "You are on the latest version."
- `miramedia/updates/service.py`: the cache time is fixed when the service is built. `reconfigure` has no caller, so a change needs a restart.
- `miramedia/scheduler_tasks/media.py`: the update notification repeats at each check while the update is available.
- `miramedia/diagnostics/scheduler.py`: `schedule_created_at` and `schedule_updated_at` are always null.
- `miramedia/scheduler_entrypoint.py`: the dedicated scheduler process does not connect the activity log handler and does not apply `[misc] development` to its log level. Its records reach only the console and the log file.
- `miramedia/logging.py`: the correlation filter cuts the ID to 32 characters. A client that sends an ID with dashes gets the full ID back in the response header, but a search of the log file for that ID finds nothing.
- `miramedia/main.py`: the app reads `[misc] metrics_public` before it loads the runtime settings. The settings API accepts and stores the key, but the metrics route ignores it.
- `miramedia/updates/service.py`: a failed forced check does not remove the older cached release. The next normal read shows the older release with the time of the failed check.
- `miramedia/logs/handler.py`: `close` checks its 5-second limit only between batches. A database that does not answer can delay the process exit for longer.
- `miramedia/storage/volumes.py`: `probe_volume` calls `Path.exists` outside its error handling. A permission error or a stale network mount makes `/api/v1/diagnostics/storage` fail, and the Storage tab then shows no counts.
- `miramedia/task_runtime.py`: the DBOS config has no log level. DBOS uses `INFO` and replaces the `WARNING` limit from `miramedia/logging.py`. It also sends its records to its own console handler, so they do not reach the log file.
- `miramedia/logs/repository.py`: the characters `%` and `_` in the module and search filters act as wildcards.
- `miramedia/observability/router.py`: each accepted report renews the 60-second limit window. A client that sends reports slowly but without a pause can reach the limit.
- `web/src/components/web-vitals.tsx`: the report path is fixed. It ignores the base path and a separate API address.
- `web/src/app/(dashboard)/dashboard/system/logs/page.tsx`: the mobile filter says "minimum level". The filter matches one exact level.

Conflicts between the docs and the code:

- `web/content/docs/configuration/authentication.mdx` and the scope label in `miramedia/auth/router.py` say that `ops:read` gives access to logs, updates, and metrics. Those routes declare no scope, so they reject every API token with 403.
- `web/content/docs/configuration/logging.mdx` has a note that suggests `MIRAMEDIA_LOG_LEVEL=DEBUG` for more detail in System, Logs. The same page gives the correct rule in another section. The database handler stays at `INFO` unless `[misc] development` is true at startup.
- `web/content/docs/configuration/logging.mdx` and `web/content/docs/user-guide/admin-tasks.mdx` describe a time filter on the Logs page. The page has none.
- The docs name the log buttons "Clear all" and "Follow". The page has "Clear" and "Tail".
- `web/content/docs/user-guide/admin-tasks.mdx` gives an old text for the storage search field. The page says "Search titles or episodes…".
- `README.md` names a System, Updates page. Updates is a tab of Settings.
- The Settings page says that changes apply immediately and need no restart. The log level for `[misc] development` changes only at startup.

Not verified:

- The speed of the storage search on a very large library. An integration test records its cost, but this review did not run it.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-SYS-01 | Find missing files with a scheduled check. The check stores its result, so the Status page can show a count and a check time without a disk walk in the request. An unreadable library root must not turn its files into missing files. | Planned | Design 387 (local plan), slice B |
| FUT-SYS-02 | Repair one file at a time from the storage detail. Each repair checks the file again, asks for a confirmation, and writes an audit record. Bulk repair is out of scope. | Planned | Design 387 (local plan), slice C |
| FUT-SYS-03 | Move the integrity rows from the Imports page to the Status page. | Planned | Design 387 (local plan), slice D |
| FUT-SYS-04 | Document and test disaster recovery: stop, dump, and restore into empty volumes. Add a recovery report without secrets and with the command text. A restore must stop when the database revision does not match the application. Media files are not part of the backup. A settings export is not a backup. | Candidate | Design 321 (local plan), plan 366 |
| FUT-SYS-05 | Write delivery log records that identify the provider and the result. The record of a sent email gives the number of recipients and the subject. | Planned | Plan 476 (local plan) |
| FUT-SYS-06 | Let an API token with the `ops:read` scope read logs, update state, metrics, and health reports. The routes need the scope declaration. See [auth](auth.md). | Planned | Design 388 (local plan) |
| FUT-SYS-08 | Show a failed update check as "not known", with the time of the last good check. | Proposal | `web/src/app/(dashboard)/dashboard/system/settings/tabs/updates-tab.tsx` |

Open questions:

- Does the Status page need a stored count of missing files, or is a list enough?
- Which repairs are safe enough to offer first?
- When do the integrity rows leave the Imports page?
- Does disaster recovery need a built-in command, or are documented commands enough?
- Must the guide cover volume snapshots?
- Does the storage search need a cost limit for very large libraries?
