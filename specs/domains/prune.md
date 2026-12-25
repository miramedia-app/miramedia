# Prune

| | |
|---|---|
| Status | Shipped, off by default. |
| Code | `miramedia/prune/`, `miramedia/scheduler_tasks/prune.py`, `web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx` |
| API prefix | `/api/v1/prune` |
| Baseline | Version 1.2.0 |

## Purpose

Prune frees disk space. It deletes the files of imported movies and episodes that match an expiry policy. It keeps the movie, show, season, and episode records. Two switches protect the library: `enabled` starts runs, and `apply` permits deletion. A run with `apply` off records its selection and deletes nothing.

## Scope and ownership

This domain owns:

- The expiry policy, the protections, candidate selection, and the preview.
- The run, its history in `prune_run`, the native prune backend, and the recycle bin.
- The list and the deletion of files that a better file replaced (`miramedia/prune/replaced.py`).

This domain does not own:

- The delete functions for movie files and episode files, the `skipped` flag, and the `prune_exempt` columns and routes. See [library](library.md).
- The `media_watch_state` and `playback_progress` tables. See [streaming and playback](streaming-and-playback.md).
- Custom watchlists. See [watchlists](watchlists.md).
- The volume probe `probe_volume`. See [system](system.md).
- `prune_empty_torrent_dirs_task`, which removes empty download folders. See [background jobs](../background-jobs.md).
- Viewing sync. Prune does not use it. See [viewing sync](viewing-sync.md).

## Concepts

| Term | Meaning |
|---|---|
| Title | One movie or one episode. Prune deletes all imported files of a title together. |
| Candidate | A title with at least one file with import status `imported`, plus the facts for the policy. |
| Rule | One of four thresholds: `watched_days`, `play_count`, `added_days`, `released_days`. |
| Protection | A hard exclusion. A protected title is never eligible. |
| Eligible | The title has no protection and passes each active rule and the grace period. |
| Trigger | The reason to select eligible titles: expiry or low free space. |
| Selected | An eligible title that a trigger chose, within the limit of the run. |
| Dry run | A run with `apply` off. |
| Volume | The disk that holds one or more library folders of titles. REQ-PRUNE-037 states when two folders are on one volume. |
| Logical size | The sum of the file sizes of a title. |
| Reclaimable bytes | The bytes that the disk gets back. A file counts only when the title holds all its hard links. |
| Keep forever | The UI name for `prune_exempt`. |

## Data model

### `prune_run`

| Column | Type | Meaning and constraints |
|---|---|---|
| `id` | UUID | Primary key. |
| `started_at` | timestamp | Start of the run. Not null. |
| `finished_at` | timestamp, null | Time of the result write. Null while the run is active. The next run sets it for a run that stopped in a crash. |
| `dry_run` | boolean | True when `apply` was off at the start. |
| `trigger` | string | `scheduled` or `manual`. The database has no check constraint. |
| `eligible_count` | integer | Eligible titles. |
| `selected_count` | integer | Selected titles. |
| `deleted_count` | integer | Titles that were deleted in full. |
| `freed_bytes` | bigint | Reclaimable bytes of the deleted titles, from the plan. |
| `error` | text, null | Error texts, joined with `; `. |
| `items` | JSONB | One object for each selected title: `kind`, `media_id`, `title`, `size_bytes`, `reason`, `result`, `message`. |

The table has no status column. These states come from the columns:

| State | Columns | Next | Changed by |
|---|---|---|---|
| Active | `finished_at` is null | Finished | `PruneService.run_once` inserts the row before it loads candidates. |
| Finished | `finished_at` is set and `error` is null | None | `_record_run` |
| Finished with errors | `finished_at` is set and `error` is set | None | `_record_run` |
| Interrupted | `finished_at` stays null after a crash | Finished with errors | The start of the next run, with the error `MiraMedia stopped before the run was complete`. |

The migration `alembic/versions/w1x2y3z4a5b6_add_prune.py` also added `movie.prune_exempt`, `show.prune_exempt`, and `media_watch_state.play_count`. Those columns belong to other domains.

## Behavior

### Candidate loading

`PruneRepository.load_candidates` builds the candidates.

1. Read the active users and the rows of `media_watch_state`.
2. Read imported movie files and imported episode files, as the config permits.
3. Read watchlist items, torrent links, playback progress, and the latest imported episode of each show.
4. Release the database session. Resolve the library paths in a worker thread.
5. Read the file sizes and link counts in a worker thread.

| ID | Requirement |
|---|---|
| REQ-PRUNE-001 | Prune must read watched state only from the native `media_watch_state` table. |
| REQ-PRUNE-002 | Prune must not call viewing sync or an external media-server API. |
| REQ-PRUNE-003 | Prune must select, size, and delete only file rows with import status `imported`. Exception: the torrent protection reads every file row of the title. |
| REQ-PRUNE-004 | A user without a watch-state row must count as not watched, with zero plays. |
| REQ-PRUNE-005 | The import date of a title must be the earliest `imported_at` of its imported files. |
| REQ-PRUNE-006 | The logical size must be 0 when one file is missing, cannot be read, is not a regular file, or resolves outside the library folder. This makes the title ineligible. |
| REQ-PRUNE-007 | Reclaimable bytes must count an inode only when the title removes all its hard links. File rows that resolve to the same path must count as one link. |
| REQ-PRUNE-008 | Path resolution during candidate loading, file sizing, volume probes, and file deletion must run off the event loop. |
| REQ-PRUNE-009 | Prune must release its database session before it resolves paths or reads file sizes. |

### Protections

`hard_excluded` in `miramedia/prune/eligibility.py` checks these protections in order:

| Order | Protection | Condition |
|---|---|---|
| 1 | `prune_exempt` | The movie, or the show of the episode, is set to Keep forever. |
| 2 | `torrent_in_flight` | Any file row of the title still has a `torrent_id`. |
| 3 | `recently_playing` | A user has playback progress that is not completed and was updated in the last 6 hours. |
| 4 | `watchlisted` | The movie, episode, or show is on a custom watchlist of any user, and `protect_watchlisted` is on. |
| 5 | `latest_episode` | The episode has the highest season and episode number of the imported episodes in its show, and `keep_latest_episode` is on. |
| 6 | `missing_file` | The logical size is 0. |
| 7 | `no_files` | The title has no file ids. |

| ID | Requirement |
|---|---|
| REQ-PRUNE-010 | A protected title must not be eligible, whatever its rules say. |
| REQ-PRUNE-011 | Keep forever, the torrent link, and recent playback must always protect a title. No setting turns them off. |
| REQ-PRUNE-012 | The latest episode must be calculated from imported episodes only, for each show. |

### Expiry rules

A rule with the value 0 is off. A title must pass every active rule.

| Rule | A title passes when |
|---|---|
| `watched_days` | The qualifying watch is at least this old. With `all`, every user must have a dated watch. With `any`, one user must. Both use the most recent dated watch. For a title with a later import, the time starts at the import. For a play that viewing sync imported, the time starts when MiraMedia saved it. |
| `play_count` | The count is at least the value. With `all`, the lowest count of all users is used. With `any`, the highest count is used. At least one qualifying user must have a watch date. The match time is not earlier than the import. |
| `added_days` | The earliest import date is at least this old. |
| `released_days` | The movie release date or the episode air date is at least this old. |

Each rule gives the time at which the title first matched. The grace period starts at the latest of these times.

| ID | Requirement |
|---|---|
| REQ-PRUNE-020 | A title must pass each active rule. |
| REQ-PRUNE-021 | No title must be eligible when all four rules are off. |
| REQ-PRUNE-022 | A title must fail an active date rule when the date is unknown. |
| REQ-PRUNE-023 | A title must become eligible only when `grace_days` passed after the latest match time of its active rules. The match time must not be earlier than the import of the title. |
| REQ-PRUNE-024 | `watched_by = "all"` must include every active user. An account that is not active must not count. |
| REQ-PRUNE-025 | A new copy of a title that was watched before must get the full `watched_days` period again, from its import. |

### Selection

1. When `expiry_enabled` is on, select eligible titles, the oldest import first, up to `max_deletes_per_run`. Titles with the same import time are in id order, and an unknown import time comes last.
2. When `space_enabled` is on and the limit is not reached, group the library folders by volume. Check each volume in path order. The first folder of a volume gives its free space.
3. Skip a volume with free space at or above `min_free_gb`.
4. On a volume below the minimum, rank the eligible titles. The order is earliest watch date, then earliest import date, then most reclaimable bytes. Unknown dates come last.
5. Select titles until the free space plus the planned bytes reaches `target_free_gb`, or the run reaches its limit.

| ID | Requirement |
|---|---|
| REQ-PRUNE-030 | A run must select nothing when both triggers are off. |
| REQ-PRUNE-031 | Expiry and free-space selection must share one limit, `max_deletes_per_run` (default 50, minimum 1). |
| REQ-PRUNE-032 | Free-space selection must select only titles on the volume that is below the minimum. |
| REQ-PRUNE-033 | Free-space selection must skip titles with zero reclaimable bytes. |
| REQ-PRUNE-034 | Free-space selection must count the bytes that expiry already selected on the same volume toward `target_free_gb`. The comparison with `min_free_gb` must use only the measured free space. |
| REQ-PRUNE-035 | A volume with unknown free space must not start free-space selection. |
| REQ-PRUNE-036 | Free-space thresholds must use GiB (1024 to the power 3 bytes). |
| REQ-PRUNE-037 | The library folders of one volume must share one free-space value. Two folders are on one volume when they have the same device number, or when the probe gives the same total size and free-space values that differ by 256 MiB or less. |

### Preview

`/api/v1/prune/preview` runs the same load and selection steps as a run. It returns the number of eligible titles, up to `limit` selected titles, and the free bytes of each probed library folder. Each item has the kind, id, title, logical size, and a reason such as `watched 40d ago; added 90d ago`.

| ID | Requirement |
|---|---|
| REQ-PRUNE-040 | The preview must not delete files, change titles, or write a `prune_run` row. |
| REQ-PRUNE-041 | The preview must work while `enabled` is off. |
| REQ-PRUNE-042 | The preview must use the saved settings of the server. |
| REQ-PRUNE-115 | The candidate query must work with a user who has linked provider accounts and with a show whose seasons are not loaded. `tests/integration/test_prune_candidates.py` runs it on PostgreSQL. |

### Run

`PruneService.run_once` handles scheduled and manual runs.

1. Return without a history row when `enabled` is off.
2. Skip the run when another run is active in the same process.
3. Insert the `prune_run` row and commit it.
4. Build the plan.
5. With `apply` on, delete the selected titles one at a time.
6. Record the result.
7. Send a notification when `notify` is on and the plan selected at least one title.

| ID | Requirement |
|---|---|
| REQ-PRUNE-050 | `enabled` and `apply` must both be off by default. |
| REQ-PRUNE-051 | A run must delete files only when `enabled` and `apply` are both on. |
| REQ-PRUNE-052 | A run must record a dry run when `apply` is off at its start. A run that starts with `apply` on is not a dry run, also when `apply` is turned off before the first deletion. |
| REQ-PRUNE-053 | A run must check both switches again before each title and stop when one is off. |
| REQ-PRUNE-054 | A run must take the title lock without waiting. It must skip a title when other work holds the lock, for example an encode. |
| REQ-PRUNE-055 | A failure of one title must not stop the run. The error must go into the run history. |
| REQ-PRUNE-056 | A notification failure must not change the recorded result. |
| REQ-PRUNE-057 | The history must have a result for each selected title: `deleted`, `failed`, `skipped`, `not_started`, or `selected` for a dry run. A failed or skipped title must have a message with the cause. |
| REQ-PRUNE-058 | A run must delete the history rows of runs that finished more than 180 days before. |

### Deletion of one title

`NativePruneBackend.apply` reloads the title before it deletes files. The facts can have changed after the plan.

1. For a run with only the free-space trigger, probe the volume in a worker thread.
2. Reload the candidate from the database and the disk.
3. Compare it with the plan and apply the policy again.
4. Delete each imported file from disk and delete its row, one file at a time.
5. Set `skipped` on the movie or episode, so automatic downloads do not get it again.

The disk step deletes every file whose name starts with a known stem of the file row and a dot. This includes subtitle and other sidecar files. A torrent copy outside the library folder stays.

| ID | Requirement |
|---|---|
| REQ-PRUNE-060 | The backend must reject a title when its file ids, library, or volume path changed after the plan. |
| REQ-PRUNE-061 | The backend must reject a title that is now protected, not eligible, or excluded by kind. |
| REQ-PRUNE-062 | With only the free-space trigger, the backend must reject a title when free space is unknown or already at the target. |
| REQ-PRUNE-063 | Deletion must use the strict mode. An error during folder listing or file deletion must keep the file row and fail the title. A folder or file that no longer exists must not count as an error. |
| REQ-PRUNE-064 | A title must be set to `skipped` only after all its imported files were deleted. File rows with another import status stay. |
| REQ-PRUNE-065 | A dry run must not set `skipped`. |
| REQ-PRUNE-066 | Prune must not delete movie, show, season, or episode records. |
| REQ-PRUNE-067 | With `recycle_days` above 0, a deletion must move the files of a title into the recycle bin and must not delete them. |
| REQ-PRUNE-068 | A move into the recycle bin must be a rename on the same disk. A rename that fails must fail the title in the same way as a deletion that fails. |

### Recycle bin

`miramedia/prune/recycle.py` owns the bin. Each library folder has one hidden folder `.miramedia-recycle`. Each deleted title is one folder in it, with the files and an `entry.json`. The file holds the title, the old folder, the deletion time, the end time, and the values of the deleted file rows. There is no database table, so the disk is the only record.

A restore moves the files back, adds the file rows again, clears `skipped`, and sets the import time to now.

| ID | Requirement |
|---|---|
| REQ-PRUNE-100 | `recycle_days` must be 0 by default. 0 deletes files at once. |
| REQ-PRUNE-101 | The entry must be on the disk before the first file moves. |
| REQ-PRUNE-102 | The end time of an entry must be fixed at the deletion. A later change of `recycle_days` must not change it. |
| REQ-PRUNE-103 | A restore must hold the title lock. It must not replace a file in the library, and it must refuse a folder outside the library folder. |
| REQ-PRUNE-104 | A restore must return 409 when the title is no longer in the library or when a file name is in use. The entry must stay. |
| REQ-PRUNE-105 | A restore that stops at any step must be safe to repeat. |
| REQ-PRUNE-106 | A daily job must delete the entries whose time ended, also when prune is off. |
| REQ-PRUNE-107 | With `apply` and `space_enabled` on, a run must first delete the oldest entries on a disk below `min_free_gb`, until the disk reaches `target_free_gb`. Then it must measure the disk again and select titles. |
| REQ-PRUNE-108 | A prune run must stop with an error before a deletion when the disk of a library does not answer in 30 seconds. |

### Cancellation and history

Each title deletion runs in its own task. `wait_owned` from `miramedia/owned_tasks.py` waits for it, also when the run is cancelled. The history write uses the same pattern.

| ID | Requirement |
|---|---|
| REQ-PRUNE-070 | A cancelled run must wait for the current title to settle and keep the title lock until then. |
| REQ-PRUNE-071 | A cancelled run must not start another title. |
| REQ-PRUNE-072 | A run that is cancelled after its history row exists must record its result with the error `cancelled` and then raise the original cancellation. When that history write fails, the run must raise a new cancellation, and the row stays unfinished. |
| REQ-PRUNE-073 | A title that was deleted in full during cancellation must count in `deleted_count` and `freed_bytes`. |
| REQ-PRUNE-074 | `deleted_count` must not include a failed, partial, or skipped title. |
| REQ-PRUNE-075 | When the history write fails, the run must try one more time and add `history write failed: <exception class>` to the error. A cancelled run must not try again. |
| REQ-PRUNE-076 | A cancellation that first arrives during the history write must not add the `cancelled` marker. |

### Replaced files

A quality upgrade keeps the old file. A replaced file is an imported file that is worse than another imported file of the same movie or episode. [Downloads](downloads.md) owns the order of the grades.

| ID | Requirement |
|---|---|
| REQ-PRUNE-109 | A replaced file must have a known quality and a variant that a quality upgrade can give, and both files must be on the disk with different paths. |
| REQ-PRUNE-110 | These files must not be replaced files: a file of a title with `prune_exempt`, a file with a linked download or whose better file has one, and a file with an unfinished playback position. |
| REQ-PRUNE-111 | A deletion must hold the lock of the title and must check these rules again. It must refuse a file name that also matches the better file. |
| REQ-PRUNE-112 | A deletion must not change the skipped state of the title. A restore from the recycle bin must not change it for a replaced file. |
| REQ-PRUNE-113 | `replaced_after_days` must be 0 by default, and 0 must be off. Above 0, the daily prune job must delete the replaced files that waited so long since the later of the two imports, at most `max_deletes_per_run` in one run. `enabled` must not be necessary. |
| REQ-PRUNE-114 | One failed file must not stop the deletion of the other files. |

## API

All routes of the prune router need an active superuser (`current_superuser`). An API token also needs the scope in the table.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/prune/preview` | superuser, API token (`ops:read`) | Show what the next run selects. Query: `limit` (1 to 500, default 50). |
| GET | `/api/v1/prune/runs` | superuser, API token (`ops:read`) | List runs, newest first. Query: `limit` (1 to 100, default 10). |
| GET | `/api/v1/prune/replaced` | superuser, API token (`ops:read`) | List the replaced files, largest first. |
| POST | `/api/v1/prune/replaced/delete` | superuser, API token (`library:write`) | Delete 1 to 500 selected files. Returns the count, the bytes, and the cause for each file that stays. |
| GET | `/api/v1/prune/recycle-bin` | superuser, API token (`ops:read`) | List the recycled titles, newest first. |
| POST | `/api/v1/prune/recycle-bin/{entry_id}/restore` | superuser, API token (`library:write`) | Put a title back. Returns 204. |
| DELETE | `/api/v1/prune/recycle-bin/{entry_id}` | superuser, API token (`library:write`) | Delete the files of one entry now. Returns 204. |
| POST | `/api/v1/prune/run` | superuser, API token (`library:write`) | Enqueue a manual run. Returns 202 with `queued: true`. |

The [library](library.md) spec owns the two Keep forever routes: `/api/v1/movies/{movie_id}/prune-exempt` and `/api/v1/shows/{show_id}/prune-exempt`. Both need a superuser and the query parameter `prune_exempt`.

| ID | Requirement |
|---|---|
| REQ-PRUNE-080 | The run route must only enqueue `prune_task` with the trigger `manual`. It must not delete files in the request. |
| REQ-PRUNE-081 | The run route must return 202 also when `enabled` is off. The task then does nothing. |

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `prune_task` | background | `0 4 * * *` | Run prune with the trigger `scheduled` or `manual`. | A repeat builds a new plan. Deleted files are no longer candidates, and each title is checked again before deletion. |

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[prune] enabled` | `false` | Permit scheduled and manual runs. |
| `[prune] apply` | `false` | Delete files. When false, a run is a dry run. |
| `[prune] include_movies` | `true` | Consider movies. |
| `[prune] include_episodes` | `true` | Consider episodes. |
| `[prune] watched_days` | `0` | Minimum days after the watch. 0 turns the rule off. |
| `[prune] play_count` | `0` | Minimum plays. 0 turns the rule off. |
| `[prune] added_days` | `0` | Minimum days after import. 0 turns the rule off. |
| `[prune] released_days` | `0` | Minimum days after release. 0 turns the rule off. |
| `[prune] watched_by` | `"all"` | `all` or `any` users for the two watch rules. |
| `[prune] grace_days` | `7` | Extra days after the rules first match. |
| `[prune] expiry_enabled` | `false` | Select all eligible titles, up to the limit. |
| `[prune] space_enabled` | `false` | Select titles on volumes with low free space. |
| `[prune] min_free_gb` | `0` | Start below this free space, in GiB. |
| `[prune] target_free_gb` | `0` | Stop at this free space, in GiB. |
| `[prune] max_deletes_per_run` | `50` | Maximum titles for each run. |
| `[prune] recycle_days` | `0` | Days in the recycle bin, up to 365. 0 deletes files at once. |
| `[prune] replaced_after_days` | `0` | Days until a replaced file is deleted, up to 365. 0 is off. |
| `[prune] keep_latest_episode` | `true` | Protect the latest imported episode of each show. |
| `[prune] protect_watchlisted` | `true` | Protect titles on custom watchlists. |
| `[prune] notify` | `true` | Send a summary after a run that selected titles. |

| ID | Requirement |
|---|---|
| REQ-PRUNE-090 | The config must reject `apply` without `enabled`, without a trigger, or without an active rule. |
| REQ-PRUNE-091 | The config must reject `space_enabled` unless `target_free_gb` is at least `min_free_gb` and `min_free_gb` is above 0. |

The settings API can override each key. See [configuration](../configuration.md).

## User interface

The Prune Settings card is on System, Settings, Libraries (`web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx`). It has these sections:

| Section | Controls |
|---|---|
| Automatic Prune | The `enabled` switch, the "Delete files" switch (`apply`), and the notification switch. |
| Rules | The kinds, the four rules, the user rule, and the grace period. |
| Deletion Triggers | Expiry, free space, and the two thresholds. |
| Protections | Latest episode, custom lists, the limit for each run, and the days in the recycle bin. |
| Preview | The selected titles, the last run with the titles that failed or were skipped, and "Run now". |
| Replaced Files | The files with a better copy, with a deletion of one file or of all files. |
| Recycle Bin | The recycled titles with "Restore" and "Delete now". Hidden while the bin is off and empty. |

- "Delete files" needs `enabled` and a confirmation. Turning `enabled` off also turns `apply` off.
- "Run now" needs saved settings, `enabled`, and a loaded preview and run history. A dialog confirms the run and states whether it deletes files.
- The card refreshes the run history every 10 seconds while it is active. It shows only the last run.
- The movie settings sheet and the show settings sheet have the Keep forever switch (`web/src/components/movies/movie-settings-sheet.tsx`, `web/src/components/shows/show-settings-sheet.tsx`).

## Failure handling and invariants

- A new instance deletes nothing.
- An unknown fact never makes a title eligible. This applies to dates, watch state, file sizes, and free space.
- One title has at most one prune deletion or encode at a time. The advisory lock works across processes.
- A title with several files is not deleted as one unit. When a later file fails, earlier files and their rows are already gone. The title is not set to `skipped`, and the run reports an error.
- A crash during a run leaves `finished_at` null. DBOS runs the task again, closes the old row, and creates a new row. See [background jobs](../background-jobs.md).
- With `recycle_days = 0`, a deletion is final.

## Security

- The prune routes and the Keep forever routes need a superuser.
- An API token needs `ops:read` to read and `library:write` to start a run. The Keep forever routes have no token scope, so they reject API tokens.
- A resolved file must be inside the configured library folder. A symlink that points outside makes the title ineligible.
- Deletion uses the title folder and known file stems, not paths from a request.
- The preview returns library folder paths to superusers.

See [security](../security.md).

## Tests

| Topic | Files |
|---|---|
| Rules, protections, selection | `tests/test_prune_eligibility.py` |
| Config validation | `tests/test_prune_config.py` |
| Candidate loading, sizes, hard links | `tests/test_prune_repository.py`, `tests/test_prune_repository_paths.py`, `tests/integration/test_prune_candidates.py` |
| Fresh check before deletion, volume probe | `tests/test_prune_backend_safety.py` |
| Strict deletion | `tests/test_prune_disk_delete.py` |
| Recycle bin, results of a run | `tests/integration/test_prune_recycle.py` |
| Replaced files | `tests/integration/test_prune_replaced.py` |
| Runs, cancellation, history writes | `tests/test_prune_service.py` |
| Routes and sessions | `tests/test_prune_router.py`, `tests/test_prune_session_factory.py` |
| Title lock | `tests/test_media_mutation_lock.py` |

Gaps found in the test names: no test covers a seeding torrent that keeps a title protected. No unit test for the settings card exists. `web/e2e/mobile-layout.spec.ts` only mocks the preview and run routes.

## Known gaps

Limits:

- A quota on one library folder makes it a different volume, although the disk is the same. Two different disks with the same size and almost the same free space count as one volume.
- Recycled files do not count as free space in the preview.
- `freed_bytes` comes from the plan, not from a new disk measurement. Sidecar sizes are not included.
- If the disk stops to answer during a deletion, the run waits and writes a warning every 5 minutes (REQ-ARCH-039).
- A play in Jellyfin counts only when [viewing sync](viewing-sync.md) imports watched titles.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|

Prune stays opt-in. A change of this policy needs an owner decision.

## Open questions

