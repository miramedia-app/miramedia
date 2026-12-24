# Viewing sync

| | |
|---|---|
| Status | Shipped, off by default. Dry run only. The write stage is not built. |
| Code | `miramedia/viewing_sync/`, `miramedia/scheduler_tasks/viewing_sync.py` |
| API prefix | None |
| Baseline | Version 1.2.0 |

## Purpose

Viewing sync compares the Jellyfin play state of mapped users with the playback state in MiraMedia. Each run stores what a later write stage could change. These records are proposals. The run also stores the items that it could not match.

The dry run changes no progress and no watched state. It gives the operator data to judge the match quality before any write exists. The owner policy keeps viewing sync in dry-run mode until the owner decides otherwise.

## Scope and ownership

This domain owns:

- The Jellyfin HTTP client and the mapping from Jellyfin items to viewing events.
- The user map, the title match, the proposal rules, and the quarantine.
- The tables `viewing_sync_cursor`, `viewing_sync_run`, `viewing_sync_proposal`, and `viewing_sync_quarantine`.
- `jellyfin_viewing_state_dry_run_task`.

This domain does not own:

- `playback_progress` and `media_watch_state`. It reads both tables through `PlaybackRepository`. See [streaming and playback](streaming-and-playback.md).
- The movie, show, season, and episode tables. See [library](library.md).
- The outbound URL rules. It uses `validate_webhook_url` from `miramedia/notifications/destination_policy.py`. See [notifications and events](notifications-and-events.md).
- The task runtime and the scheduler. See [background jobs](../background-jobs.md).

### What a run never does

- It never writes `playback_progress` or `media_watch_state`.
- It never writes to Jellyfin. The client sends only `GET` requests.
- It never creates a user, a movie, a show, an episode, or a file.
- It never matches a title by name, year, path, or duration.
- It never removes an item from a watchlist.
- It has no HTTP router, no settings tab, and no page.

## Concepts

| Term | Meaning |
|---|---|
| Connector | The external server type. The only value is `jellyfin`. |
| User map | The configured pairs of a Jellyfin user ID and a MiraMedia user ID. |
| Run | One poll of Jellyfin, stored in `viewing_sync_run`. |
| Viewing event | One Jellyfin item with its play state for one user (`ExternalViewingEvent`). |
| Play signal | A sign that the user played the item: a last played date, a play count above 0, or a position above 0. |
| Match | The result of the search for the event in the MiraMedia library: `unique`, `ambiguous`, or `unmatched`. |
| Proposal | A stored record of the action that a write stage could take for one event. |
| Skip | A proposal that says that nothing must change, with a reason. |
| Quarantine | A stored record of an event that the run could not match or could not trust. |
| Cursor | The last played date up to which a run already read the items of one Jellyfin user. |
| Payload digest | A SHA-256 hash of the connector, user, item, position, duration, played flag, and last played date. |

## Data model

All tables are in `miramedia/viewing_sync/models.py`.

### `viewing_sync_cursor`

One row for each connector and Jellyfin user.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `connector` | string(32) | Connector name | Primary key, part 1 |
| `connector_user_id` | string(64) | Jellyfin user ID | Primary key, part 2 |
| `min_last_played_date` | timestamp with time zone | Lower limit for the next read | Nullable |
| `updated_at` | timestamp with time zone | Time of the last write | Not null, default now |

The migration `alembic/versions/s7t8u9v0w1x2_add_per_user_viewing_sync_cursors.py` replaced one shared cursor with one cursor for each user. It copied the old value to each user in the configured map.

### `viewing_sync_run`

One row for each run.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Run ID | Primary key |
| `connector` | string(32) | Connector name | Not null |
| `started_at` | timestamp with time zone | Start time | Not null, default now, indexed |
| `finished_at` | timestamp with time zone | End time | Nullable |
| `status` | string(16) | State of the run | Not null, default `running` |
| `metrics` | JSONB | Counters of the run | Not null, default empty |
| `error_redacted` | text | Error text after redaction | Nullable |

| `status` | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| `running` | The run started and has no result | `success`, `error` | `ViewingSyncRepository.start_run` |
| `success` | The run finished and every user fetch succeeded | None | `ViewingSyncRepository.finish_run` |
| `error` | The run failed, or at least one user fetch failed | None | `ViewingSyncRepository.finish_run` |

### `viewing_sync_proposal`

One row for each uniquely matched event of a run, skips included.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Proposal ID | Primary key |
| `run_id` | UUID | Run | Not null. References `viewing_sync_run.id`, delete cascades, indexed |
| `connector` | string(32) | Connector name | Not null |
| `connector_user_id` | string(64) | Jellyfin user ID | Not null |
| `connector_item_id` | string(64) | Jellyfin item ID | Not null |
| `miramedia_user_id` | UUID | Mapped user | Nullable. No foreign key |
| `media_kind` | string(16) | `movie` or `episode` | Nullable |
| `media_id` | UUID | Movie or episode | Nullable. No foreign key |
| `file_id` | UUID | Imported file that progress would use | Nullable. No foreign key |
| `action` | string(32) | Proposed action | Not null |
| `reason` | string(64) | Reason code | Nullable |
| `match_confidence` | string(16) | `unique` | Nullable |
| `conflict_reason` | string(64) | `manual_precedence` or `local_precedence` | Nullable |
| `payload_digest` | string(64) | Payload digest of the event | Not null |
| `position_ms` | integer | Remote position | Nullable |
| `duration_ms` | integer | Remote duration | Nullable |
| `completed` | boolean | Computed completed flag | Nullable |
| `remote_at` | timestamp with time zone | Remote last played date | Nullable |
| `created_at` | timestamp with time zone | Insert time | Not null, default now |

An index on `connector`, `connector_user_id`, and `connector_item_id` supports the search for the previous digest. A proposal has no state that changes after the insert.

### `viewing_sync_quarantine`

One row for each event that the run did not trust.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row ID | Primary key |
| `run_id` | UUID | Run | Not null. References `viewing_sync_run.id`, delete cascades, indexed |
| `reason` | string(32) | Quarantine reason | Not null |
| `connector_user_id` | string(64) | Jellyfin user ID | Not null |
| `connector_item_id` | string(64) | Jellyfin item ID | Not null |
| `item_type` | string(16) | `movie` or `episode` | Not null |
| `provider_ids` | JSONB | Provider IDs of the item | Not null, default empty |
| `candidate_mira_ids` | JSONB | MiraMedia IDs that matched | Not null, default empty |
| `title` | text | Item title | Not null, default empty |
| `year` | integer | Production year | Nullable |
| `series_name` | text | Show name | Nullable |
| `season` | integer | Season number | Nullable |
| `episode` | integer | Episode number | Nullable |
| `created_at` | timestamp with time zone | Insert time | Not null, default now, indexed |

## Behavior

### Run the dry run

`ViewingSyncDryRunService.poll_once` in `miramedia/viewing_sync/service.py` does the work. The task calls it with a background database session.

1. Stop when `enabled` is false.
2. Validate the user map. Stop when it is invalid or empty.
3. Insert a run with the status `running`.
4. Load the IDs of all movies, shows, seasons, and episodes, and the cursors of the mapped users.
5. Commit and release the database session.
6. Read Jellyfin in a worker thread.
7. Match each event and build a proposal or a quarantine record.
8. Insert the records.
9. Move the cursors.
10. Purge old records.
11. Write the status, the counters, and the redacted error to the run.
12. The task commits.

| ID | Requirement |
|---|---|
| REQ-VS-001 | The task must stop without a run and without a request when `[viewing_sync] enabled` is false. |
| REQ-VS-002 | The service must stop without a run when the user map is empty, and must log `viewing_sync_disabled_no_user_map`. |
| REQ-VS-003 | The service must stop without a run when the user map is invalid, and must log `viewing_sync_config_error`. |
| REQ-VS-004 | A run must not call a write method of the playback repository. |
| REQ-VS-005 | A run must release its database session before it calls Jellyfin. |
| REQ-VS-006 | A run must call Jellyfin in a worker thread, so that the event loop stays free. |
| REQ-VS-007 | A run must load the library catalog one time, for any number of events. |
| REQ-VS-008 | A run must read progress, watched states, files, and previous digests in batches of at most 200 keys. |
| REQ-VS-009 | The records and the cursor changes of a run must commit in one transaction. |
| REQ-VS-010 | The playback package must not import the viewing sync package. |

### Map users

The operator writes the map by hand in `[viewing_sync.jellyfin.user_map]`. A key is a Jellyfin user ID. A value is a MiraMedia user ID.

| ID | Requirement |
|---|---|
| REQ-VS-020 | A value in the user map must be a valid UUID. |
| REQ-VS-021 | Two Jellyfin users must not map to the same MiraMedia user. |
| REQ-VS-022 | When `enabled` is true, an invalid UUID or a duplicate target must fail the configuration load. |
| REQ-VS-023 | The service must ignore a map entry with an empty key. |
| REQ-VS-024 | The service must read the Jellyfin user list first, and must read items only for mapped users in that list. |
| REQ-VS-025 | A mapped user who is not in the Jellyfin list must be logged as `viewing_sync_user_missing` and skipped. The run must continue with the other users. |
| REQ-VS-026 | The service must not match users by name or email. |

The Jellyfin ID must be equal to the `Id` value of the Jellyfin API, character by character. The code removes only spaces at both ends of the key.

### Read Jellyfin

The client is `JellyfinClient` in `miramedia/viewing_sync/jellyfin/client.py`. It sends two kinds of requests:

| Request | Use |
|---|---|
| `GET /Users` | List of user IDs and names |
| `GET /Items` | Movies and episodes with user data for one user |

The item request is recursive, asks for `Movie` and `Episode`, and uses pages of 100 items. It asks for provider IDs, user data, season and episode numbers, runtime, series ID, type, name, production year, and series name. When the user has a cursor, the request sends it as `minLastPlayedDate` in UTC.

| ID | Requirement |
|---|---|
| REQ-VS-030 | The client must refuse to start without a URL or an API key. |
| REQ-VS-031 | The client must check the URL and every resolved address before the first request. |
| REQ-VS-032 | The client must reject a URL with user information, and must always reject link-local, multicast, and unspecified addresses. |
| REQ-VS-033 | The client must reject private and loopback addresses when `allow_private_network` is false. |
| REQ-VS-034 | The client must reject `http://` when `allow_insecure_transport` is false. |
| REQ-VS-035 | The client must send the API key only in the `Authorization` header. |
| REQ-VS-036 | The client must try a request at most 3 times, with waits of 0.5 and 1 second, after a transport error or the status 408, 429, 500, 502, 503, or 504. |
| REQ-VS-037 | The client must raise an error for any other status of 400 or higher without a retry. |
| REQ-VS-038 | The client must read pages until it has `TotalRecordCount` items or gets an empty page. A missing `TotalRecordCount` must count as 0, so the read stops after the first page. |
| REQ-VS-039 | The service must drop an item without a play signal, and an item that is not a movie or an episode. |
| REQ-VS-040 | The service must convert Jellyfin ticks to milliseconds with 10,000 ticks for each millisecond. |
| REQ-VS-041 | The service must read a last played date without a time zone as UTC. An invalid date must count as no date for the proposal and the cursor. Exception: any text that is not empty in the date field still counts as a play signal (REQ-VS-039). |

### Match a title

The match uses provider IDs only. Provider ID names are not case-sensitive. An IMDb ID without the `tt` prefix gets it.

For a movie:

1. Compare the IMDb ID with `imdb_id`, and with `external_id` of rows from the `native` metadata provider.
2. If there is no hit, compare the TMDB ID with `external_id` of `tmdb` rows.
3. If there is no hit, compare the TVDB ID with `external_id` of `tvdb` rows.

For an episode:

1. Reject an item that covers more than one episode.
2. Reject an item without a season number or an episode number.
3. Match the show with the same three steps. The code uses the provider IDs of the episode item, not the IDs of the series. See "Known gaps".
4. Find the episode by the season number and the episode number.

| ID | Requirement |
|---|---|
| REQ-VS-050 | The first step that finds one title must win. |
| REQ-VS-051 | A step that finds more than one title must give `ambiguous`, and the match must stop there. |
| REQ-VS-052 | A movie event without provider IDs must be quarantined as `missing_provider_ids`. An episode event without provider IDs must get the same reason, unless REQ-VS-054 or REQ-VS-055 applies first. |
| REQ-VS-053 | An event with provider IDs and no hit must be quarantined as `zero_matches`, unless REQ-VS-054 applies first. |
| REQ-VS-054 | An episode event with an end number that differs from its episode number must be quarantined as `multi_episode`. |
| REQ-VS-055 | An episode event without a season number or an episode number must be quarantined as `zero_matches`, unless REQ-VS-054 applies first. |
| REQ-VS-056 | A special must match only an episode in season 0. |

### Choose the file

Progress belongs to a file, but Jellyfin state belongs to a title. The run chooses one imported file for each user and title (`bulk_pick_playable_files` in `miramedia/viewing_sync/files.py`).

1. Prefer a file with incomplete progress of this user.
2. Then prefer the newest progress.
3. Then prefer the newest import.
4. Then use the file ID.

| ID | Requirement |
|---|---|
| REQ-VS-060 | The run must consider only files with the import status `imported`. |
| REQ-VS-061 | A title without an imported file must be quarantined as `no_playable_file`. |

### Build a proposal

`build_proposal` in `miramedia/viewing_sync/proposal.py` applies the first rule that fits.

| Order | Condition | Action | Reason |
|---|---|---|---|
| 1 | The remote date is more than 1 hour in the future | `quarantine` | `clock_skew` |
| 2 | The title has a manual watched state | `skip_manual` | `manual_watch_state` |
| 3 | The digest equals the previous digest of the same user and item | `skip_no_op` | `same_digest` |
| 4 | The position is below 5 seconds, the item is not completed, and the play count is 0 | `skip_noise_floor` | `below_noise_floor` |
| 5 | Local progress exists, and the remote date is not more than 5 seconds newer | `skip_local_newer` | `local_newer` |
| 6 | The item is not played and has no position | `delete_progress` or `clear_derived_watched` | `remote_unplayed` |
| 7 | The item is completed | `set_derived_watched` | `remote_completed` |
| 8 | All other events | `upsert_progress` | `remote_in_progress` |

An event is completed when Jellyfin says that it is played, or when the position reaches the completion threshold of MiraMedia. See [streaming and playback](streaming-and-playback.md) for the threshold.

| ID | Requirement |
|---|---|
| REQ-VS-070 | A manual watched state must block every proposal to change the title, for progress and for the watched state. |
| REQ-VS-071 | A uniquely matched event with a playable file and the same digest as the latest proposal of the same user and item must give `skip_no_op`, also in the same run. The checks for clock skew and for a manual watched state come first. After a purge of the earlier proposal, the event can give a change proposal again. |
| REQ-VS-072 | A play count alone must not mark an event as completed. |
| REQ-VS-073 | An event without a remote date must count as newer than the local progress. |
| REQ-VS-074 | When local progress exists for the chosen file, a remote date that is not more than 5 seconds newer than its `updated_at` must give `skip_local_newer`, unless one of the rules 1 to 4 in the table above applies first. |
| REQ-VS-075 | For `remote_unplayed`, the action must be `delete_progress` when local progress exists, and `clear_derived_watched` otherwise. |
| REQ-VS-076 | A run must store skips as proposal rows. |
| REQ-VS-077 | A uniquely matched event with a playable file and a remote date more than 1 hour in the future must be stored in the quarantine as `clock_skew`, and must not be stored as a proposal. An event that fails the match or has no playable file keeps that quarantine reason. |

### Quarantine reasons

| Reason | Cause |
|---|---|
| `unmapped_user` | The event has a user who is not in the user map. The run reads only mapped users, so this is a second check. |
| `missing_provider_ids` | The item has no provider ID. |
| `zero_matches` | No title or no episode fits, or the episode has no season number or no episode number. |
| `ambiguous_matches` | More than one title or episode fits. |
| `multi_episode` | The item covers more than one episode. |
| `no_playable_file` | The title has no imported file. |
| `clock_skew` | The remote date is more than 1 hour in the future. |

A quarantine row is a report. No code reads it, retries it, or resolves it.

### Move the cursor

The cursor of a user is the newest last played date that a run read for that user.

| ID | Requirement |
|---|---|
| REQ-VS-080 | Each Jellyfin user must have an independent cursor. |
| REQ-VS-081 | A user without a cursor must get a full read. |
| REQ-VS-082 | When the run reaches the cursor step, the cursor of each user with a successful read must move to the newest valid last played date of the movies and episodes that the run read. The service does not compare this date with the stored cursor. An error that stops the run before that step must not move a cursor. |
| REQ-VS-083 | A date more than 1 hour in the future must not move the cursor. The check uses the time at the start of the read. |
| REQ-VS-084 | A read that returns no valid date must not change the cursor. |
| REQ-VS-085 | A failed read of a user must not move the cursor of that user. |
| REQ-VS-086 | A user who is missing in Jellyfin must keep the cursor. |
| REQ-VS-087 | A quarantined event with a valid date must still move the cursor. |

The consequence of REQ-VS-087 is that a quarantined item returns only when its last played date reaches the cursor again. A fix of the provider IDs in Jellyfin does not bring the item back on its own.

### Report failures

| Failure | Run status | Effect |
|---|---|---|
| A Jellyfin error during the item read of one user | `error` | The run stores the results of the other users and moves their cursors. The counter `errors` goes up by 1 for each failed user. |
| A Jellyfin error during the start or the user list | `error` | The run stores no events. `error_redacted` holds the error text. |
| Any other error during the read, for example invalid JSON | `error` | The run stores no events and moves no cursor. |
| Any other error in the process step | `error` | See "Failure handling and invariants". |
| A mapped user is missing | `success` | The run logs a warning. |

| ID | Requirement |
|---|---|
| REQ-VS-090 | A Jellyfin error during the item read of one user must not stop the read of the other users. Any other error, for example invalid JSON, must stop the read for all users. |
| REQ-VS-091 | A run with at least one failed user must have the status `error`. |
| REQ-VS-092 | The service must remove the configured API key and token values from the stored error text. |
| REQ-VS-093 | The service must log one `viewing_sync_dry_run_item` line for each proposal and one `viewing_sync_dry_run_summary` line for each run. A run whose final status write fails has no summary line. |

### Counters of a run

`metrics` holds these keys (`DryRunMetrics` in `miramedia/viewing_sync/schemas.py`):

| Group | Keys |
|---|---|
| Users | `users_mapped`, `users_seen` |
| Items | `items_seen`, `items_with_play_signal`, `unique_matches` |
| Match failures | `ambiguous_count`, `unmatched_with_ids`, `unmatched_without_ids`, `multi_episode_quarantine`, `quarantine_count` |
| Skips | `manual_block_count`, `skipped_local_newer`, `skipped_noise_floor`, `skipped_no_op` |
| Proposed changes | `proposed_progress_upserts`, `proposed_progress_deletes`, `proposed_watched_sets`, `proposed_watched_clears` |
| Errors | `errors` |

`miramedia/viewing_sync/metrics.py` also defines process counters for Prometheus: `viewing_sync_items_seen`, `viewing_sync_unique_matches`, `viewing_sync_quarantined`, `viewing_sync_poll_errors`, `viewing_sync_users_missing`, and `viewing_sync_user_fetch_errors`.

### Purge old records

| ID | Requirement |
|---|---|
| REQ-VS-100 | A purge must delete proposals and quarantine rows that are older than `retention_days`, in each table on its own. |
| REQ-VS-101 | A purge must not change a table that has at most `retention_min_rows` rows. |
| REQ-VS-102 | A purge must not run when `retention_days` is zero or negative. |
| REQ-VS-103 | A purge must run only inside a run that read Jellyfin without a run-level failure. |

## API

None. The domain has no HTTP route.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `jellyfin_viewing_state_dry_run_task` | background | From `poll_interval_minutes`. Default hourly (`0 */1 * * *`) | Run the dry run | It changes no playback data. An interrupted run rolls back its records and cursors, so the next run reads the same items again. The digest turns a repeated event into `skip_no_op`. |

Schedule rules in `miramedia/scheduler.py` (`get_dynamic_schedule_targets`):

- A value below 1 becomes 1.
- A value below 60 gives a cron expression in minutes.
- A value of 60 or more gives whole hours and drops the rest. For example, 90 minutes gives a run every hour.
- The schedule exists also when viewing sync is off. The task then stops at once.

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[viewing_sync] enabled` | `false` | Allows the dry run. |
| `[viewing_sync] poll_interval_minutes` | `60` | Time between runs. |
| `[viewing_sync] retention_days` | `14` | Age limit of proposals and quarantine rows. |
| `[viewing_sync] retention_min_rows` | `5000` | Row count at or below which the purge skips a table. |
| `[viewing_sync.jellyfin] url` | empty | Base URL of Jellyfin. `config.example.toml` shows `http://jellyfin:8096`. |
| `[viewing_sync.jellyfin] api_key` | empty | Jellyfin API key. |
| `[viewing_sync.jellyfin] allow_private_network` | `true` | Allows private and loopback addresses. |
| `[viewing_sync.jellyfin] allow_insecure_transport` | `true` | Allows `http://`. |
| `[viewing_sync.jellyfin] timeout_seconds` | `30` | Timeout of a Jellyfin request. |
| `[viewing_sync.jellyfin] user_map` | empty | Map of Jellyfin user IDs to MiraMedia user IDs. |

The settings API does not include this section. An operator changes the file or the `MIRAMEDIA_VIEWING_SYNC__` environment variables and restarts the app. See [configuration](../configuration.md).

## User interface

None for proposals, quarantine rows, or runs. An operator can use these sources:

- The system logs show the log lines of a run.
- The Status page shows the schedule of the task. See [system](system.md).
- The database holds the four tables.

## Failure handling and invariants

- The playback state is the same before and after a run.
- A run never guesses. An unclear match always goes to the quarantine.
- A crash after the start leaves a run with the status `running`. The service commits that row before it calls Jellyfin. No code repairs it.
- A crash before the final commit loses the records and cursor changes of the run. The next run reads the items again.
- A database error in the process step can also make the final status write fail. The task then rolls back, and the run stays `running`.
- The task catches every error of the service, rolls back, and logs it. A failed run does not fail the task.
- When viewing sync is turned off, the stored rows stay.
- A deleted MiraMedia user, title, or file does not remove the proposals that name it.

## Security

- The API key comes from the configuration. The service removes it from the text of a Jellyfin client error before it stores the text in the run.
- The Jellyfin URL passes the outbound address rules. `allow_private_network` and `allow_insecure_transport` are on by default, because Jellyfin is usually on the same local network.
- The domain has no route, so no user can read the viewing history of another user through it.
- The tables hold the viewing history of mapped users and the titles of quarantined items. A person with database access can read them.
- The tables do not hold Jellyfin file paths.
- The API key needs read access only.

## Tests

| Topic | Files |
|---|---|
| Client, pages, retries, redaction | `tests/test_jellyfin_viewing_client.py` |
| Title match | `tests/test_viewing_sync_matcher.py` |
| Proposal rules | `tests/test_viewing_sync_proposal.py` |
| Batches, digests, file choice, package boundary | `tests/test_viewing_sync_repository.py` |
| Run flow, cursors, user failures, no playback writes | `tests/test_viewing_sync_service.py` |
| Task registration and default | `tests/test_viewing_sync_scheduler.py` |

Test gaps:

- No test uses a real PostgreSQL session for a run.
- No test uses a recorded Jellyfin response for an episode with episode-level provider IDs.
- No test runs `purge_stale_rows`. The service tests replace it with a mock.

## Known gaps

Defects:

- Episode events use only the provider IDs of the episode item to find the show. `jellyfin_item_to_event` in `miramedia/viewing_sync/jellyfin/client.py` copies `ProviderIds` of the item. `match_episode` in `miramedia/viewing_sync/matcher.py` compares these IDs with the provider IDs of the shows. The client asks for `SeriesId`, but no code reads it, and no request gets the provider IDs of the series. The design requires the IDs of the series.
  - An episode item that holds only its own episode IDs ends as `zero_matches`.
  - An episode item without provider IDs ends as `missing_provider_ids`.
  - An episode item matches its show only when its `ProviderIds` hold an ID of the series.
  - An episode ID that is equal to the ID of another show in the same provider matches the wrong show, when that show has the same season and episode number.
  - Movies are not affected. The IDs that a real Jellyfin server sends for an episode are not verified, so the share of episodes in quarantine is not known.
- The `remote_unplayed` rule gives `clear_derived_watched` when there is no local progress and no derived watched state. The proposal then changes nothing.
- An item that the user set to unplayed, with no position and a play count of 0, gives `skip_noise_floor`. The rule for unplayed items applies only when the play count is above 0.
- `remote_unplayed` stores one action. When progress and a derived watched state both exist, only `delete_progress` is stored.

Limits:

- `ViewingSyncProposal.created_at` in `miramedia/viewing_sync/models.py` uses the start time of the transaction. When one run stores two proposals for the same user and item, both have the same time. The next run can then use the digest of either proposal as the latest one.
- `_resolve_matched_events` in `miramedia/viewing_sync/service.py` runs three reads at the same time on one database session. SQLAlchemy does not support concurrent tasks on one session. The effect on a real database is not verified.
- Old rows in `viewing_sync_run` are never deleted.
- The number of missing users is only in the logs and in a process counter. The run row does not store it, and the run can still be `success`.
- A failed user read stores no reason. The log line has the user ID only.
- The Prometheus counters live in the process that runs the task. The dedicated scheduler process has no HTTP server, so nothing can read its counters.
- A change that does not give Jellyfin a newer last played date can stay invisible after the first full read, because of the cursor.
- Not verified. The client sends the cursor as `minLastPlayedDate` and does not filter the items again. If the Jellyfin server ignores this parameter, every run reads all items of the user.
- A cursor in the future that was stored before the current check existed is not repaired. Not verified whether such rows exist.
- The local time check uses the progress time only. It does not use the time of a derived watched state.
- Jellyfin is the only connector. `_CONNECTOR` in the service and the client import are fixed.

Differences from the design:

- The design says that the played flag of Jellyfin must not force the completed flag when the duration is known. The code treats the played flag as completed at any position. Plan 595 (local plan) made this change on purpose, and `tests/test_viewing_sync_proposal.py` covers it.

Conflicts between the docs and the code:

- `web/content/docs/configuration/viewing-sync.mdx` says that `retention_min_rows` is the number of newest rows that stay. The code deletes every row over the age limit when the table has more rows than this value. Fewer rows can stay.
- `web/content/docs/configuration/viewing-sync.mdx` says that stored rows remain until the retention purge after viewing sync is turned off. The purge runs only inside a run, so the rows stay without a limit.
- `web/content/docs/configuration/viewing-sync.mdx` says that duplicate targets abort the run. With `enabled = true`, they fail the configuration load.

## Future direction

The owner started and shipped only the dry run. Design 386 describes later stages. No research source records an owner approval for the write stage. It is a candidate, not approved work.

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-VS-01 | Settings form and review screen | Planned | Plan 472 (local plan) |
| FUT-VS-02 | Write stage for progress (slice B) | Candidate | Design 386 (local plan) |
| FUT-VS-03 | Write stage for watched states (slice C) | Candidate | Design 386 (local plan) |
| FUT-VS-04 | Jellyfin webhook (slice D) | Candidate | Design 386 (local plan) |
| FUT-VS-05 | Trakt history import (slice E) | Candidate | Design 386 (local plan) |
| FUT-VS-06 | Two-way sync (slice F) | Candidate | Design 386 (local plan) |
| FUT-VS-07 | Second connector for Emby or Plex | Candidate | Plan 517 (local plan) |
| FUT-VS-08 | Match episodes with the provider IDs of the series | Proposal | Gap in this spec, and a rule of Design 386 |

### Rules for every later stage

- Viewing sync stays off by default.
- An ambiguous or unmatched event never causes a write.
- A manual watched state always wins. An import never adds, changes, or deletes a manual row.
- State belongs to the mapped user only. No shared household state exists.
- Progress uses an existing imported file. An import never creates a file or a title.
- A repeated event changes nothing, also not `updated_at`.
- An item that is missing from a Jellyfin read never deletes local state.
- Logs contain no API key, webhook secret, or server URL.
- Each connector produces the same `ExternalViewingEvent` record and uses the same match and conflict rules.

### FUT-VS-01: Settings form and review screen

- **Intent.** An operator can configure viewing sync and inspect its results without file edits or SQL.
- **Behavior.** The settings API gets a `viewing_sync` section with all keys of this spec and a masked API key. A new router under the planned prefix `viewing-sync` gives superusers read access to runs, proposals, quarantine rows, and the Jellyfin user list. Lists have pages. Proposals have filters for the run and the action. A page shows the counters of the last run, both tables, and an editor for the user map.
- **Constraints.** The routes are read-only. There is no **Apply** control. The page says that nothing is marked as watched. The user list returns the ID and the name only. The server releases the database session before it asks Jellyfin. An empty user map during setup must not delete cursors.

### FUT-VS-02: Write stage for progress

- **Intent.** Progress from Jellyfin appears in Continue Watching.
- **Behavior.** The stage applies `upsert_progress` and `delete_progress` for matched events. The first rollout uses one mapped user. Conflicts use the rules of this spec: the remote date must be more than 5 seconds newer than the local time.
- **Constraints.** The design sets a gate before the stage can start. At least 95 percent of the items with a provider ID must have a unique match. Fewer than 5 percent of those items can be unmatched. No ambiguous item can be classified as unique. All mapped users must be found. The stage writes nothing to Jellyfin. The rollback is to turn off the connector. A user can also clear all viewing activity.
- **Needed first.** A later plan must define the accuracy thresholds, the conflict policy, safe repetition, and the rollback. It must store the last applied digest of each item. The defects in "Known gaps" affect the gate results.

### FUT-VS-03: Write stage for watched states

- **Intent.** A title that a user finished in Jellyfin counts as watched in MiraMedia.
- **Behavior.** The stage applies `set_derived_watched` and `clear_derived_watched`. It uses the existing service path, so the automatic removal from watchlists also applies.
- **Constraints.** It writes derived states only. It never uses the route that clears a manual state. It handles each episode on its own, also when a user marks a season in Jellyfin.
- **Effect on other domains.** The [prune](prune.md) domain reads `media_watch_state`. After this stage, a Jellyfin play could make a title a prune candidate. The owner must accept this effect first.

### FUT-VS-04: Jellyfin webhook

- **Intent.** A change in Jellyfin arrives faster than the next poll.
- **Behavior.** The Jellyfin webhook plugin sends events with a shared secret in a header. The poll stays and corrects missed events.
- **Constraints.** The receiver compares the secret in constant time. It accepts only TLS or loopback. It rejects an event time more than 5 minutes from the server time. It can limit the source addresses. It ignores users who are not in the map. It drops a repeated event for 10 minutes, and it merges frequent progress events.

### FUT-VS-05: Trakt history import

- **Intent.** A user can import a watched history from Trakt.
- **Constraints.** Trakt IDs are strong, but its progress is a percentage and its completion limit is 80 percent. The import must convert both to the rules of MiraMedia. The import uses the same match, quarantine, and conflict rules. Trakt needs OAuth, and the credential storage has no design.

### FUT-VS-06: Two-way sync

- **Intent.** Progress in MiraMedia also appears in Jellyfin.
- **Constraints.** This needs a separate owner approval. Each side changes its time when it receives a write, so a loop can start. The design requires a generation token to stop the loop. The API key needs write access. Manual states and different completion rules can conflict.

### FUT-VS-07: Second connector

- **Intent.** Households with Emby or Plex can also produce dry-run proposals.
- **Behavior.** One new client maps its data to `ExternalViewingEvent`. The service chooses the client by connector. The work covers one server type, chosen by how close its API is to the current record.
- **Constraints.** Dry run only and off by default. The Jellyfin path does not change. Plex webhooks stay out, because their documentation gives no signature.

### FUT-VS-08: Episode match with series IDs

- **Intent.** Episode events match the show that the design names.
- **Behavior.** The client reads the provider IDs of the series through `SeriesId` and gives them to the show match. The season and episode numbers stay the second key.
- **Constraints.** The read must stay limited, for example one lookup for each series in a run.

### Open questions

- Does the owner approve a write stage at all? The current policy is dry run only.
- Does a manual watched state also block progress import? The current code and the design say yes.
- Which file gets the progress when a title has several files? The design recommends the current rule.
- Is a webhook with a header secret acceptable, or does the sync stay poll-only?
- Must missing IMDb IDs be filled in before the match results count?
- Does Jellyfin or MiraMedia decide when a title is completed? The design and the code differ.
