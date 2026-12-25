# Background jobs

This spec describes the queued and scheduled work of MiraMedia 1.2.0. It owns the task runtime, the schedules, the scheduler leader, and worker health. The domain specs own the rules inside each task.

## Purpose and scope

Background jobs do work that does not fit in a web request. Examples are imports, automatic downloads, metadata refresh, and cleanup. DBOS runs the jobs. It keeps its queues, jobs, and schedules in the PostgreSQL schema `dbos`, so MiraMedia needs no separate message broker.

Encodes and encode previews do not use the task lanes. They have their own worker loops in the same scheduler process. See [encode](domains/encode.md).

## Terms

| Term | Meaning |
|---|---|
| Task | A registered function with a name and a lane |
| Job | One run of a task, stored as a DBOS workflow |
| Lane | A queue with a limit on parallel jobs |
| Schedule | A cron rule that starts a task |
| Leader | The one process that runs jobs and schedules |

## Runtime

### Tasks

The `@task` decorator in `miramedia/task_runtime.py` registers a function and returns a `TaskSpec`.

| Field | Content |
|---|---|
| `name` | Module name and function name, joined by a colon |
| `lane` | `interactive` or `background` |
| `workflow` | The DBOS workflow, which has one step |
| `fn` | The function |

There are two ways to run a task:

- Call the `TaskSpec`. The function runs in the current process and makes no job.
- Call `enqueue`. A DBOS client writes a job to the lane. Any process can do this. The call returns the job ID.

Task arguments use a portable JSON format, so they must be JSON values.

### Lanes

| Lane | Default limit | Setting | Use |
|---|---|---|---|
| `interactive` | 8 | `MIRAMEDIA_INTERACTIVE_TASK_LIMIT` | Work that a user starts: add a title, scan the library, or resolve an import |
| `background` | 2 | `MIRAMEDIA_BACKGROUND_TASK_LIMIT` | Scheduled imports, sweeps, and cleanup |

The minimum for each lane is 1. The older setting `MIRAMEDIA_RECEIVER_MAX_TASKS` divides one total into 80 percent and 20 percent. The leader reads the limits when it starts, so a change needs a restart.

### Runtime start

`run_task_runtime` does these steps in the leader:

1. Create or upgrade the `dbos` schema. An advisory lock prevents two migrations at the same time.
2. Launch DBOS. It puts interrupted jobs of the same runtime version back in their lanes. A job that a schedule started has no lane of its own, so it goes to an internal DBOS queue.
3. Register the two lanes with their limits.
4. Move waiting and interrupted jobs of an older runtime version to the current version. A job from `enqueue` keeps its lane, and a job that a schedule started goes to the internal queue.
5. Write the schedules.
6. Wait for the stop signal.
7. Stop DBOS. This does not cancel jobs that still run. They end when the process ends, or continue in the API process if only the scheduler stops. The next leader runs them again.

### Rules

| ID | Requirement |
|---|---|
| REQ-JOB-001 | Each task must have a unique name. A duplicate name must stop the import. |
| REQ-JOB-002 | A job in a lane must survive a restart of the process. |
| REQ-JOB-003 | A job that a crash interrupts must run again from the start, until the limit in REQ-JOB-005. |
| REQ-JOB-004 | Each task must be safe to repeat, because a crash can cause a second run. |
| REQ-JOB-005 | Recovery must stop after the limit of 3 recovery attempts. |
| REQ-JOB-006 | A job that ends with an exception must not run again automatically. |
| REQ-JOB-007 | One tick of one schedule must start its task one time. The tick makes a cron wrapper job, and the wrapper starts the task as a child job. The ID of the wrapper job contains the task name and the tick time. |
| REQ-JOB-008 | Task arguments must be JSON values. |

`enqueue` does not remove duplicates. Two calls make two jobs. The task bodies control the overlap (see [locks](#locks)).

Most task bodies catch and log their own errors. Such a job ends as successful in DBOS. The next tick is then the retry.

## Tasks

`miramedia/scheduler.py` defines 28 tasks. All cron times are UTC. The task names in the table have the module prefix `miramedia.scheduler:` in the database.

A schedule with "from config" uses the key in [config-driven schedules](#config-driven-schedules).

| Task | Lane | Schedule | What it does | Owner spec | Why it is safe to repeat |
|---|---|---|---|---|---|
| `import_all_movie_torrents_task` | background | From config, default `*/5 * * * *` | Imports finished movie downloads | [imports](domains/imports.md) | It skips imported downloads and downloads that are not due for a retry |
| `import_all_show_torrents_task` | background | From config, default `*/5 * * * *` | Imports finished show downloads | [imports](domains/imports.md) | It skips imported downloads and downloads that are not due for a retry |
| `detect_finished_downloads_task` | background | `* * * * *` | Finds finished downloads and queues both import tasks | [downloads](domains/downloads.md) | It writes the same status again, and the import skips imported downloads |
| `update_all_movies_metadata_task` | background | `0 0 * * 1` | Refreshes movie metadata, then runs automatic downloads | [metadata](domains/metadata.md) | It selects only titles that are due, and updates replace old values |
| `update_all_shows_metadata_task` | background | `0 0 * * 1` | Refreshes show metadata, then runs automatic downloads | [metadata](domains/metadata.md) | It selects only titles that are due, and updates replace old values |
| `auto_download_missing_episodes_task` | background | From config, default `0 */1 * * *` | Finds and downloads missing episodes | [downloads](domains/downloads.md) | It skips existing files, active downloads, and titles in their wait time |
| `auto_download_missing_movies_task` | background | From config, default `0 */1 * * *` | Finds and downloads missing movies | [downloads](domains/downloads.md) | It skips existing files, active downloads, and titles in their wait time |
| `add_show_task` | interactive | None | Adds a show that a user selected, then runs an automatic download | [library](domains/library.md) | A show that exists already is not added again |
| `add_movie_task` | interactive | None | Adds a movie that a user selected, then runs an automatic download | [library](domains/library.md) | A movie that exists already is not added again |
| `observe_release_feeds_task` | background | From config, default `*/15 * * * *` | Reads one release feed that is due | [feeds](domains/feeds.md) | A lease claims the source, and the task only records what it sees |
| `jellyfin_viewing_state_dry_run_task` | background | From config, default `0 */1 * * *` | Compares viewing state and records proposals | [viewing sync](domains/viewing-sync.md) | It records proposals only and continues from a saved position for each user |
| `scan_encode_queue_task` | background | From config, default `0 0 * * *` | Finds files that need an encode | [encode](domains/encode.md) | The queue rejects a file that already has a waiting or running job |
| `scan_missing_subtitles_task` | background | From config, default `0 */6 * * *` | Finds and downloads missing subtitles | [subtitles](domains/subtitles.md) | It selects only files without the wanted subtitles |
| `scheduled_library_scan_task` | background | From config, default `0 */6 * * *` | Scans the library directories | [imports](domains/imports.md) | It reads the disk again and reconciles the stored results |
| `fulfill_approved_requests_task` | background | From config, default `0 */2 * * *` | Adds and downloads approved requests | [requests](domains/requests.md) | A title is not added twice, and a request with a linked download starts no other download |
| `check_for_updates_task` | background | From config, default `0 0 * * *` | Checks for a new release | [system](domains/system.md) | It only reads the release list and can send one notification |
| `verify_imported_files_task` | background | From config, default `0 0 * * 0` | Compares files with their stored checksums | [imports](domains/imports.md) | It writes a result only if the row did not change after the read |
| `reclaim_stale_queued_imports_task` | background | `*/10 * * * *` | Releases imports that stopped | [imports](domains/imports.md) | A claim token prevents a change to an import that another run owns |
| `cleanup_old_logs_task` | background | `0 3 * * *` | Deletes old activity log rows | [system](domains/system.md) | It deletes by age |
| `cleanup_poster_variants_task` | background | `30 3 * * *` | Deletes unused resized images and keeps the cache below 512 MiB | [metadata](domains/metadata.md) | The image route makes a deleted variant again |
| `cleanup_hls_cache_task` | background | `30 3 * * *` | Deletes old HLS cache directories | [streaming and playback](domains/streaming-and-playback.md) | It deletes by age and size and skips recent use |
| `prune_empty_torrent_dirs_task` | background | `45 3 * * *` | Deletes empty download directories older than 24 hours | [downloads](domains/downloads.md) | It deletes only empty directories and protects active downloads |
| `purge_old_indexer_query_results_task` | background | `15 3 * * *` | Deletes old search results | [indexers](domains/indexers.md) | It deletes by age |
| `cleanup_old_notifications_task` | background | `0 3 * * *` | Deletes old notifications that are read | [notifications and events](domains/notifications-and-events.md) | It deletes by age |
| `prune_task` | background | `0 4 * * *` | Finds expired titles and deletes them if deletion is enabled | [prune](domains/prune.md) | It makes a new plan for each run and locks each title |
| `cleanup_expired_manual_parse_tokens_task` | background | `*/15 * * * *` | Deletes manual download tokens older than 30 minutes | [downloads](domains/downloads.md) | It deletes by age |
| `save_native_resume_data_task` | background | `*/5 * * * *` | Saves the resume data of the native torrent client | [downloads](domains/downloads.md) | It replaces the same files with current data |
| `purge_old_task_runs_task` | background | `30 3 * * *` | Deletes old job records | This spec | It deletes by age |

`miramedia/imports/tasks.py` registers two more tasks: `run_library_scan_task` and `resolve_import_task`. Both use the interactive lane and have no schedule. A user action starts them. The application thus has 30 tasks in total. See [imports](domains/imports.md).

Some tasks stop at once when their feature is off:

| Task | Condition to do work |
|---|---|
| `scheduled_library_scan_task` | `[imports] auto_scan_enabled` |
| `verify_imported_files_task` | `[misc] integrity_check_enabled` |
| `observe_release_feeds_task` | `[misc] release_feeds_enabled` |
| `jellyfin_viewing_state_dry_run_task` | `[viewing_sync] enabled` |
| `fulfill_approved_requests_task` | `[requests] enabled` |
| `scan_encode_queue_task` | Encoding is enabled |
| `scan_missing_subtitles_task` | Subtitles and the native subtitle search are enabled |
| `check_for_updates_task` | `[updates] enabled` |
| `prune_task` | `[prune] enabled` |
| `save_native_resume_data_task` | `[torrents.native] enabled` |
| `cleanup_old_notifications_task` | `[notifications.native] enabled`, and `[notifications.native] retention_days` is more than 0 |
| `cleanup_old_logs_task` | `[misc] log_retention_days` is more than 0 |
| `purge_old_indexer_query_results_task` | `[misc] indexer_query_result_retention_days` is more than 0 |
| `cleanup_hls_cache_task` | `[streams] hls_cache_max_gb` and `[streams] hls_cache_max_age_days` are more than 0 |

### Other ways to start a task

| Source | Task |
|---|---|
| A user adds a title | `add_show_task` or `add_movie_task` |
| A user approves a request | `fulfill_approved_requests_task` |
| `/api/v1/encode/scan` | `scan_encode_queue_task` |
| A user starts a prune | `prune_task`, with the trigger `manual` |
| A user starts a library scan or resolves an import | `run_library_scan_task` or `resolve_import_task` |
| `detect_finished_downloads_task` | Both import tasks |
| Start of the embedded scheduler | Both import tasks and both metadata tasks |

The embedded scheduler waits 30 seconds after the start, and then queues the four startup tasks 8 seconds apart. If the Cloudflare bypass warms at startup, the scheduler also waits for it, up to the browser launch timeout.

## Schedules

### Fixed schedules

The task table shows the fixed cron rules. The two import tasks have a fixed rule only as a fallback. The config value replaces it.

### Config-driven schedules

`get_dynamic_schedule_targets` in `miramedia/scheduler.py` makes these schedules from the config:

| Key | Default | Tasks |
|---|---|---|
| `[misc] import_sweep_interval_minutes` | 5 | `import_all_movie_torrents_task`, `import_all_show_torrents_task` |
| `[misc] auto_download_interval_hours` | 1 | `auto_download_missing_episodes_task`, `auto_download_missing_movies_task` |
| `[misc] release_feeds_poll_interval_minutes` | 15 | `observe_release_feeds_task` |
| `[misc] integrity_check_interval_hours` | 168 | `verify_imported_files_task` |
| `[encode] scan_interval_hours` | 24 | `scan_encode_queue_task` |
| `[subtitles.native] scan_interval_hours` | 6 | `scan_missing_subtitles_task` |
| `[imports] auto_scan_interval_hours` | 6 | `scheduled_library_scan_task` |
| `[requests] fulfill_interval_hours` | 2 | `fulfill_approved_requests_task` |
| `[updates] check_interval_hours` | 24 | `check_for_updates_task` |
| `[viewing_sync] poll_interval_minutes` | 60 | `jellyfin_viewing_state_dry_run_task` |

An interval of N hours below 24 becomes `0 */N * * *`. An interval of N minutes becomes `*/N * * * *`. An interval of 60 minutes or more becomes full hours. The minimum is 1. The config has no maximum for these keys. The function `_interval_cron` in `miramedia/scheduler.py` makes the rule.

A cron step counts from the start of each hour or day. It is not an exact interval:

| Value | Real result |
|---|---|
| 45 minutes | Runs at minute 0 and minute 45 |
| 90 minutes | Runs each hour |
| 5 hours | Runs at 00, 05, 10, 15, and 20 |
| 16 hours | Runs at 00 and 16, so the gaps are 16 and 8 hours. Each value from 13 to 23 has uneven gaps. |
| 24 to 47 hours | Runs each day at 00:00 UTC |
| 168 to 191 hours | Runs each Sunday at 00:00 UTC |
| 672 hours (28 days) or more | Runs on the first day of each month at 00:00 UTC |
| Other values from 48 hours | Counts as full days. 72 hours becomes `0 0 */3 * *`, and the count starts again on the first day of each month. |

Only 1, 2, 3, 4, 6, 8, 12, 24, and 168 hours give an equal distance between the runs. The guides state this rule.

### Schedule storage and refresh

`sync_schedules` writes one row for each schedule to `dbos.workflow_schedules`. It deletes rows for schedules that are not wanted. `refresh_dynamic_schedules` does the same after a settings change.

| ID | Requirement |
|---|---|
| REQ-JOB-009 | A settings save, reset, import, or override removal must refresh the schedules without a restart. |
| REQ-JOB-010 | A failed schedule refresh must not make the settings change fail. |
| REQ-JOB-011 | The runtime must delete a stored schedule that is not in the current catalog. |
| REQ-JOB-012 | A tick for an unknown task must write a warning and do nothing. |
| REQ-JOB-013 | The scheduler must not run all the ticks that it missed while it was stopped. |
| REQ-JOB-035 | An interval of 24 to 47 hours must run each day at 00:00 UTC. An interval of 168 to 191 hours must run each Sunday at 00:00 UTC. An interval of 28 days or more must run on the first day of each month. |

When a schedule has run before, the start of the runtime looks back 30 seconds for a missed tick.

## Locks

| Lock | Scope | Protects |
|---|---|---|
| `import_sweep_lock` and `run_unless_locked` in `miramedia/scheduler_tasks/locks.py` | One process | One run of a sweep, or one title in an automatic download |
| Leadership lock | All processes on one database | One scheduler leader |
| Schema lock | All processes on one database | One migration of the `dbos` schema |
| `miramedia/media_mutation_lock.py` | All processes on one database | Encodes, prune deletes, and the delete and move actions of a user, for one movie or one episode. Imports do not take it. |

The locks in `miramedia/scheduler_tasks/locks.py` are asyncio locks. They do not work across processes. They are sufficient only because one leader runs all jobs.

| ID | Requirement |
|---|---|
| REQ-JOB-014 | A sweep that uses `run_unless_locked` must skip its run when the same sweep is active in the process. |
| REQ-JOB-015 | Encode, prune, and the delete and move routes of the library must hold the PostgreSQL title lock while they change the files of a title. |

## Leadership

One process runs the workers. `miramedia/scheduler_leadership.py` uses a PostgreSQL session advisory lock on one held connection.

1. A process tries to take the lock one time at startup.
2. The leader checks every 15 seconds that its connection still holds the lock. Each check has a limit of 5 seconds. A leader that loses its connection can thus overlap with a new leader until its next check fails.
3. If the check fails, the leader stops all its workers. Jobs that already run can continue (see [known gaps](#known-gaps)).
4. At shutdown, the leader releases the lock after all workers have stopped.

| Mode | Lock not acquired | Leadership lost or worker failed |
|---|---|---|
| Embedded in the API | The process serves the API only | The workers stop, and the API continues |
| Dedicated scheduler | The process exits with code 1 | The process exits with code 1, and Docker can restart it |

| ID | Requirement |
|---|---|
| REQ-JOB-016 | Only the holder of the leadership lock must start the workers for jobs, schedules, encodes, and previews. |
| REQ-JOB-017 | A process that loses leadership must stop its workers. Jobs that already run are an exception in the embedded scheduler, because they continue in the API process. |
| REQ-JOB-018 | The leadership lock must be the last scheduler resource to be released. Jobs that already run are an exception, because the release does not wait for them. |
| REQ-JOB-019 | If one scheduler worker stops without a request, the process must stop the other scheduler workers. The exception in REQ-JOB-017 applies here also. |

## Dedicated scheduler process

`miramedia/scheduler_entrypoint.py` runs the scheduler without HTTP. It does these steps:

1. Import the application, which registers the tasks and runs the directory checks.
2. Create the database engines.
3. Handle `SIGTERM` and `SIGINT`.
4. Start notification delivery health and the event bridge.
5. Load the saved settings. A failure exits with code 1.
6. Take leadership. A failure exits with code 1.
7. Start the task runtime, the encode loop, the preview loop, health reports, and the leadership monitor.
8. Wait for a signal, a worker failure, or a loss of leadership.

| ID | Requirement |
|---|---|
| REQ-JOB-020 | A stop by an operator must exit with code 0 after step 3, unless a worker failed at the same time. A `SIGTERM` before step 3 ends the process with the default signal result. |
| REQ-JOB-021 | A worker failure or a loss of leadership must exit with code 1. |
| REQ-JOB-022 | Each asynchronous shutdown step must have a limit of 10 seconds. The stop of DBOS is an exception, because it blocks the event loop and the limit cannot act. |

The dedicated process does not run migrations, does not add the built-in indexer sites, and does not queue the startup tasks. The API must do the migrations first. See [architecture](architecture.md#docker) for the upgrade order.

## Worker health

The table `scheduler_worker_health` has one row for each role: `tasks`, `encode`, and `preview`. `miramedia/scheduler_worker_health.py` owns the rules.

| Column | Content |
|---|---|
| `role` | Primary key |
| `phase` | `starting`, `running`, `stopped`, or `failed` |
| `owner_epoch`, `owner_token` | The leader that owns the row |
| `observed_at` | Time of the last report, from the database clock |
| `error_class` | Class name of the error, only for `failed` |
| `stop_reason` | `graceful`, `fail_stop`, `leadership_lost`, or `not_started`, only for `stopped` |

The reader calculates one of these states: `healthy`, `starting`, `stopped`, `failed`, `stale`, or `unknown`.

| ID | Requirement |
|---|---|
| REQ-JOB-023 | Each running worker must report every 15 seconds. |
| REQ-JOB-024 | A `starting` or `running` row must become `stale` when it is older than 45 seconds. |
| REQ-JOB-025 | A `stopped` or `failed` row must not become `stale`. |
| REQ-JOB-026 | A former leader must not overwrite the row of the current leader. |
| REQ-JOB-027 | The table must store the class of an error and not its message. |
| REQ-JOB-028 | A failed health write must not stop a worker. |
| REQ-JOB-029 | Age calculations must use the database clock. |

An administrator reads the state through `/api/v1/diagnostics/scheduler`. The response also contains the schedules and the number of waiting jobs. The panel is on the Status page (`web/src/app/(dashboard)/dashboard/system/status/scheduler-panel.tsx`). See [system](domains/system.md).

## Background services

Background work has no web request, so it cannot use the route dependencies. `miramedia/background_services.py` builds the services instead.

| Context manager | Gives |
|---|---|
| `bg_show_service` | Show service |
| `bg_movie_service` | Movie service |
| `bg_torrent_service` | Torrent service |
| `bg_imports_service` | Session and imports service |
| `bg_request_service` | Request service and repository |
| `bg_subtitle_service` | Subtitle service |

The background pool has 10 connections plus 10 overflow connections by default. It is separate from the request pool, so a long sweep cannot use all the connections of the web interface. See [data model](data-model.md).

| ID | Requirement |
|---|---|
| REQ-JOB-030 | A `bg_*_service` helper must use a session from the background pool. |
| REQ-JOB-031 | A helper must commit when its block ends normally and roll back when the block raises. The session that `bg_imports_service` gives is an exception: the helper does not commit it, and the import queue code commits its own work. |
| REQ-JOB-032 | A task must not hold a session during slow external work. It must open short sessions before and after the work. `resolve_import_task` and the automatic import of a library scan break this rule. |

## Job record retention

`purge_old_task_runs_task` deletes job records that ended more than 7 days ago. It works in batches of 500 and deletes child jobs with their parent.

| ID | Requirement |
|---|---|
| REQ-JOB-033 | Job records with the state successful, error, or cancelled must be deleted by the first daily purge that runs 7 days or more after their end. |
| REQ-JOB-034 | The purge must not delete waiting or running jobs. |

## Sources

- Code: `miramedia/task_runtime.py`, `miramedia/scheduler.py`, `miramedia/scheduler_entrypoint.py`, `miramedia/scheduler_leadership.py`, `miramedia/scheduler_worker_health.py`, `miramedia/scheduler_tasks/`, `miramedia/background_services.py`, `miramedia/startup.py`, `miramedia/imports/tasks.py`, `miramedia/settings/router.py`.
- Unit tests: `tests/test_task_runtime.py`, `tests/test_scheduler.py`, `tests/test_scheduler_registration_snapshot.py`, `tests/test_scheduler_tasks.py`, `tests/test_scheduler_maintenance_tasks.py`, `tests/test_scheduler_leadership.py`, `tests/test_scheduler_worker_health.py`, `tests/test_scheduler_worker_health_publish.py`, `tests/test_scheduler_entrypoint_settings.py`, `tests/test_scheduler_container_recipe.py`, `tests/test_background_services.py`, `tests/test_sweep_session_release.py`.
- PostgreSQL tests: `tests/integration/test_refresh_dynamic_schedules.py`, `tests/integration/test_scheduler_leadership.py`, `tests/integration/test_scheduler_worker_health.py`.
- User guide: `web/content/docs/advanced-features/performance.mdx`.

## Known gaps

Defects in code:

- A process tries to become the leader only at startup (`miramedia/startup.py`). After the embedded leader stops, no other API worker takes over until a restart.
- The purge does not select jobs that reached the recovery limit, so their records stay (`miramedia/task_runtime.py`).
- The move of older jobs in `miramedia/task_runtime.py` ignores delayed jobs and cron wrapper jobs of an older version.
- The dedicated scheduler does not connect the database log handler (`miramedia/scheduler_entrypoint.py`). Its messages are thus not in the activity log. This comes from code reading.
- The dedicated scheduler does not apply `MIRAMEDIA_THREADPOOL_SIZE` (`miramedia/scheduler_entrypoint.py`).
- The metadata refresh tasks have no overlap lock (`miramedia/media_service.py`). The weekly run and the startup run can overlap. Their automatic download step also does not take the sweep lock, so it can overlap with the automatic download tasks. The lock for one title still applies.
- `DBOS.destroy()` does not cancel task bodies, because they run on the main event loop (`miramedia/task_runtime.py`). After a loss of leadership or a worker failure in the embedded scheduler, they continue in the API process. A new leader can run the same job at the same time. This breaks REQ-JOB-017 and comes from code reading, not from a live run.
- `DBOS.destroy()` blocks the event loop, so the limit of 10 seconds cannot act on it (`miramedia/task_runtime.py`). This breaks REQ-JOB-022.
- After a crash, a job that a schedule started runs from an internal DBOS queue and not from its lane (`miramedia/task_runtime.py`). The lane limit does not apply to it. This comes from code reading.
- Ticks continue while the background lane is full, so jobs of short schedules can collect in the queue (`miramedia/scheduler.py`).
- A lane limit that is not a number stops the task runtime (`miramedia/task_runtime.py`).
- A library scan row can stay in the running state after a crash (`miramedia/imports/tasks.py`). A new scan from a user is then rejected until a later scan run resets the row.
- A crashed prune run leaves a `prune_run` row without an end time (`miramedia/prune/service.py`).
- Encode recovery, encode jobs, and prune can wait without a limit on a disk mount that does not answer (`miramedia/encode/worker.py`, `miramedia/encode/service.py`, `miramedia/encode/commit.py`, `miramedia/prune/service.py`).
- Imports, metadata refreshes, and the library route `POST /api/v1/movies/{movie_id}/library` or `POST /api/v1/shows/{show_id}/library` do not take the title lock in `miramedia/media_mutation_lock.py`. They can change the files or the library name of a title while an encode or a prune works on it.
- `resolve_import_task` keeps one background session object for the full resolve, which includes disk work (`miramedia/imports/tasks.py`). The scan path releases the database connection before its disk work (`miramedia/imports/service.py`). The later import steps were not traced. (Not verified.) The automatic import of a library scan reads the title and then renames and reads the source directory with the same session open. This breaks REQ-JOB-032.
- The schema lock in `miramedia/task_runtime.py`, the import queue rebuild in `miramedia/imports/queue/sync.py`, and the administrator promotion in `miramedia/auth/startup_migrations.py` use the same advisory lock key. They can block each other without need.

Stale text:

- `miramedia/scheduler_tasks/encode.py`, `miramedia/scheduler_tasks/maintenance.py`, and `miramedia/imports/tasks.py` still name the former task library.
- The user guides give the cleanup times without a time zone. The times are UTC.

Not verified:

- The dedicated scheduler container was not checked against a live stack for this spec. No record of such a check was found.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-JOB-01 | Make library scans safe after a crash: a file lock around scan imports and manual resolves, file work that survives cancellation, an owner for each `scan_run` row, a takeover rule, and a way to clear a stuck state. | Candidate | Design 636 (local plan) |
| FUT-JOB-02 | Add a deadline for owned disk work on a mount that does not answer. This needs its own design. | Candidate | Plans 646, 680, and 701 (local plans) |
| FUT-JOB-03 | Check the dedicated scheduler container against a live stack and record the result. | Candidate | Plan 642 (local plan) |
| FUT-JOB-05 | Let a standby API worker try again to become the leader. | Proposal | Known gap in this spec |
| FUT-JOB-06 | Delete the records of jobs that reached the recovery limit. | Proposal | Known gap in this spec |
| FUT-JOB-07 | Connect the database log handler in the dedicated scheduler. | Proposal | Known gap in this spec |

Open questions:

- How much of Design 636 is still necessary now that DBOS runs interrupted jobs again?
- Must cron times follow `[misc] timezone` and not UTC?
- Must a second click on the same action join the waiting job?
