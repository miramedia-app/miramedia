# Viewing sync

| | |
|---|---|
| Status | Shipped, off by default. The write options are off by default. |
| Code | `miramedia/viewing_sync/`, `miramedia/scheduler_tasks/viewing_sync.py` |
| API prefix | `/api/v1/viewing-sync`, `/api/v1/users/me/trakt` |
| Baseline | Version 1.2.0 |

## Purpose

Viewing sync compares the play state of users in Jellyfin, Emby, or Trakt with the playback state in MiraMedia. Each run stores a proposal for each play, and the items that it could not match.

By default, a run changes no progress and no watched state. It gives the operator data to judge the match quality. Two options then let a run write playback positions and watched states into MiraMedia. A third option writes the plays of MiraMedia into Jellyfin or Emby.

## Scope and ownership

This domain owns:

- The HTTP clients for Jellyfin, Emby, and Trakt, and the mapping from their items to viewing events.
- The Trakt connection of each user.
- The message that starts a run (webhook).
- The user map, the title match, the proposal rules, and the quarantine.
- The tables `viewing_sync_cursor`, `viewing_sync_run`, `viewing_sync_proposal`, `viewing_sync_quarantine`, and `trakt_account`.
- `jellyfin_viewing_state_dry_run_task`.

This domain does not own:

- `playback_progress` and `media_watch_state`. It reads both tables through `PlaybackRepository` and writes them through `PlaybackService.import_play`. See [streaming and playback](streaming-and-playback.md).
- The movie, show, season, and episode tables. See [library](library.md).
- The outbound URL rules. It uses `validate_webhook_url` from `miramedia/notifications/destination_policy.py`. See [notifications and events](notifications-and-events.md).
- The task runtime and the scheduler. See [background jobs](../background-jobs.md).

### What a run never does

- It never writes `playback_progress` or `media_watch_state` while both write options are off.
- It never changes a manual watched state, and it never deletes progress or clears a watched state.
- It never writes to Jellyfin or Emby while `push_plays` is off. It never marks a title as unplayed there.
- It never writes to Trakt.
- It never creates a user, a movie, a show, an episode, or a file.
- It never matches a title by name, year, path, or duration.

## Concepts

| Term | Meaning |
|---|---|
| Connector | The external server type: `jellyfin`, `emby`, or `trakt`. |
| User map | The configured pairs of a Jellyfin or Emby user ID and a MiraMedia user ID. For Trakt, each connected user is an own pair. |
| Run | One poll of one connector, stored in `viewing_sync_run`. |
| Viewing event | One Jellyfin item with its play state for one user (`ExternalViewingEvent`). |
| Play signal | A sign that the user played the item: a last played date, a play count above 0, or a position above 0. |
| Match | The result of the search for the event in the MiraMedia library: `unique`, `ambiguous`, or `unmatched`. |
| Proposal | A stored record of the action for one event. With the matching write option, the run also applies it. |
| Write option | `apply_progress` or `apply_watched`. |
| Push | The write of the plays of MiraMedia into Jellyfin or Emby. |
| Skip | A proposal that says that nothing must change, with a reason. |
| Quarantine | A stored record of an event that the run could not match or could not trust. |
| Cursor | The last played date up to which a run already read the items of one Jellyfin user. |
| Payload digest | A SHA-256 hash of the connector, user, item, position, duration, played flag, and last played date. |

## Data model

All tables are in `miramedia/viewing_sync/models.py`.

### `viewing_sync_cursor`

One row for each connector and external user. In this section and in the rules below, Jellyfin also stands for Emby, when the text does not name a difference.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `connector` | string(32) | Connector name and the write options of the run: `jellyfin`, `jellyfin+progress`, `jellyfin+watched`, or `jellyfin+progress+watched`. The same forms exist for `emby` and `trakt`. The position of the push has the name `jellyfin>push` or `emby>push` | Primary key, part 1 |
| `connector_user_id` | string(64) | Jellyfin user ID | Primary key, part 2 |
| `min_last_played_date` | timestamp with time zone | Lower limit for the next read | Nullable |
| `updated_at` | timestamp with time zone | Time of the last write | Not null, default now |

The migration `alembic/versions/s7t8u9v0w1x2_add_per_user_viewing_sync_cursors.py` replaced one shared cursor with one cursor for each user. It copied the old value to each user in the configured map. The migration `alembic/versions/e47b1c9d5a20_add_viewing_sync_applied_at.py` deleted all cursors, because an episode event now has different IDs.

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
| `running` | The run started and has no result | `success`, `partial`, `error` | `ViewingSyncRepository.start_run` |
| `success` | The run finished without a problem | None | `ViewingSyncRepository.finish_run` |
| `partial` | The run read at least one user, but a mapped user is missing, a user could not be read, or an item could not be written | None | `ViewingSyncRepository.finish_run` |
| `error` | The run failed, or it could not read any user | None | `ViewingSyncRepository.finish_run` |

### `viewing_sync_proposal`

One row for each uniquely matched event of a run, skips included. An event that did not change since the last proposal gets no row.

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
| `applied_at` | timestamp with time zone | Time at which the run wrote the change | Nullable |

An index on `connector`, `connector_user_id`, and `connector_item_id` supports the search for the previous digest. Only `applied_at` changes after the insert.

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

### `trakt_account`

One row for each user who connected a Trakt account. The model is `TraktAccount` in `miramedia/viewing_sync/trakt/accounts.py`.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `user_id` | UUID | MiraMedia user | Primary key. References `user.id`, delete cascades |
| `access_token` | text | Token for requests. Empty after Trakt ended the connection | Not null |
| `refresh_token` | text | Token for the next access token. It works one time | Not null |
| `expires_at` | timestamp with time zone | End of the access token | Not null |
| `connected_at` | timestamp with time zone | Time of the connection | Not null |

## Behavior

### Do a run

`ViewingSyncService` in `miramedia/viewing_sync/service.py` does the work. The task calls `poll_once` for Jellyfin or Emby, and then `poll_trakt`, with a background database session. Each connector has an own run. An error in one of them does not stop the other one.

1. Stop when `enabled` is false.
2. Validate the user map. Stop when it is invalid or empty.
3. Insert a run with the status `running`.
4. Load the IDs of all movies, shows, seasons, and episodes, and the cursors of the mapped users.
5. Commit and release the database session.
6. Read the external server in a worker thread.
7. Match each event and build a proposal or a quarantine record.
8. Insert the records and commit.
9. Apply the proposals of the write options that are on.
10. Move the cursors.
11. Send the plays of MiraMedia, if `push_plays` is on.
12. Purge old records.
13. Write the status, the counters, and the redacted error to the run.
14. The task commits.

| ID | Requirement |
|---|---|
| REQ-VS-001 | The task must stop without a run and without a request when `[viewing_sync] enabled` is false. |
| REQ-VS-002 | The service must stop without a run when the user map is empty, and must log `viewing_sync_disabled_no_user_map`. |
| REQ-VS-003 | The service must stop without a run when the user map is invalid, and must log `viewing_sync_config_error`. |
| REQ-VS-004 | While `apply_progress` and `apply_watched` are false, a run must not change progress or a watched state. |
| REQ-VS-005 | A run must release its database session before it calls Jellyfin. |
| REQ-VS-006 | A run must call Jellyfin in a worker thread, so that the event loop stays free. |
| REQ-VS-007 | A run must load the library catalog one time, for any number of events. |
| REQ-VS-008 | A run must read progress, watched states, files, and previous digests in batches of at most 200 keys, one statement at a time. |
| REQ-VS-009 | The records of a run must commit before the first write to the playback state. The cursor changes must commit after the last write. |
| REQ-VS-010 | The playback package must not import the viewing sync package. |

### Map users

The operator selects an account for each Jellyfin user on the Settings page, or writes the map in `[viewing_sync.jellyfin.user_map]`. A key is a Jellyfin user ID. A value is a MiraMedia user ID.

| ID | Requirement |
|---|---|
| REQ-VS-020 | A value in the user map must be a valid UUID. |
| REQ-VS-021 | Two Jellyfin users must not map to the same MiraMedia user. |
| REQ-VS-022 | When `enabled` is true, an invalid UUID or a duplicate target must fail the configuration load and a save of the settings. |
| REQ-VS-023 | The service must ignore a map entry with an empty key or an empty value. The settings page writes an empty value for a user that must not be synced. |
| REQ-VS-024 | The service must read the Jellyfin user list first, and must read items only for mapped users in that list. |
| REQ-VS-025 | A mapped user who is not in the Jellyfin list must be logged as `viewing_sync_user_missing` and counted in the run. The run must continue with the other users. |
| REQ-VS-026 | The service must not match users by name or email. |

The comparison of Jellyfin IDs ignores hyphens, upper case, and spaces at both ends (`guid_key`).

### Read Jellyfin

The client is `JellyfinClient` in `miramedia/viewing_sync/jellyfin/client.py`. It sends these requests to read:

| Request | Use |
|---|---|
| `GET /Users` | List of user IDs and names |
| `GET /Items` | Movies and episodes with user data for one user |
| `GET /Items` with `ids` | Provider IDs of the series of the played episodes, 50 in each request |

The item request is recursive, asks for `Movie` and `Episode`, and uses pages of 100 items. It asks for provider IDs, user data, season and episode numbers, runtime, series ID, type, name, production year, and series name. Jellyfin has no filter for the played date. The request thus sorts by `DatePlayed`, the newest date first, and the client stops the read at the first item that is older than the cursor minus 1 day. Items without a date come last.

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
| REQ-VS-038 | The client must read pages until it has `TotalRecordCount` items, gets an empty page, or reaches the limit of the cursor. A missing `TotalRecordCount` must count as 0, so the read stops after the first page. |
| REQ-VS-039 | The service must drop an item without a play signal, and an item that is not a movie or an episode. |
| REQ-VS-040 | The service must convert Jellyfin ticks to milliseconds with 10,000 ticks for each millisecond. |
| REQ-VS-041 | The service must read a last played date without a time zone as UTC. An invalid date must count as no date for the proposal and the cursor. Exception: any text that is not empty in the date field still counts as a play signal (REQ-VS-039). |
| REQ-VS-042 | With a cursor, the client must stop the read at the first item with a last played date more than 1 day before the cursor, or without a date. |
| REQ-VS-043 | An episode event must have the provider IDs of its series. The IDs of the episode item must not be used. A run must read the IDs of each series at most one time. |
| REQ-VS-044 | When a page change makes the read return an item two times, the run must use only the first one. |

### Emby

`server = "emby"` selects Emby. Emby has nearly the same API, so the same client reads it with these differences:

| Topic | Jellyfin | Emby |
|---|---|---|
| Key | `Authorization` header | `X-Emby-Token` header |
| Users | `GET /Users` | `GET /emby/Users/Query` |
| Items | `GET /Items` with `userId` | `GET /emby/Users/{id}/Items` |
| Write | `POST /UserItems/{item}/UserData` | `POST /emby/Users/{id}/Items/{item}/UserData` |
| Item fields | The user data is complete | The request must name the last played date and the play count |

| ID | Requirement |
|---|---|
| REQ-VS-134 | The two servers must use one settings section, one user map, and the same rules. Records and cursors must have the name of the server, so a change of the server starts a full read. |

Plex is not a connector. Each Plex user needs an own token, and its webhooks have no signature.

### Trakt

`TraktClient` in `miramedia/viewing_sync/trakt/client.py` reads `GET /sync/history` and `GET /sync/playback` of each connected user. The operator creates a Trakt application and enters its client ID. The device flow of Trakt needs no client secret.

A user connects an account in My Account:

1. The server asks Trakt for a code, and the page shows the code and the address of Trakt.
2. The user signs in at Trakt and enters the code.
3. The page asks the server at the interval of Trakt, until Trakt gives the tokens.
4. The server stores the tokens.

| ID | Requirement |
|---|---|
| REQ-VS-135 | Trakt must be off without `client_id` or while viewing sync is off. The page must then not show the card. |
| REQ-VS-136 | A run must read only the active users with a connection. It must use the write options of the operator. |
| REQ-VS-137 | A run must refresh an access token one day before its end. It must reserve the refresh token first, because each token works one time, and must hold no transaction during the request. |
| REQ-VS-138 | When Trakt refuses a token, the connection must become "lost" with empty tokens. The page must ask the user to connect again. |
| REQ-VS-139 | A title in the history is completed. Its date is the date of the newest play. A paused title has a position from the percentage and the runtime of Trakt. When a title is in both lists, the history must win. |
| REQ-VS-140 | A play without a date must be ignored. |
| REQ-VS-141 | After "too many requests" (429), the client must wait for the time that Trakt gives, at most 30 seconds, and must try at most 3 times. |
| REQ-VS-142 | The end of a connection must delete the row and must revoke the token at Trakt. When Trakt does not answer, the row is still deleted. Imported plays stay. |

### Match a title

The match uses provider IDs only. Provider ID names are not case-sensitive. An IMDb ID without the `tt` prefix gets it.

For a movie:

1. Compare the IMDb ID with `imdb_id`, and with `external_id` of rows from the `native` metadata provider.
2. If there is no hit, compare the TMDB ID with `external_id` of `tmdb` rows.
3. If there is no hit, compare the TVDB ID with `external_id` of `tvdb` rows.

For an episode:

1. Reject an item that covers more than one episode.
2. Reject an item without a season number or an episode number.
3. Match the show with the same three steps and the provider IDs of the series.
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
| 3 | The digest equals the previous digest of the same user and item | `skip_no_op`, not stored | `same_digest` |
| 4 | The position is below 5 seconds and the item is not completed | `skip_noise_floor` | `below_noise_floor` |
| 5 | The item is completed and the title is already watched | `skip_no_op` | `already_watched` |
| 6 | Local state exists, and the remote date is not more than 5 seconds newer | `skip_local_newer` | `local_newer` |
| 7 | The item is completed | `set_derived_watched` | `remote_completed` |
| 8 | All other events | `upsert_progress` | `remote_in_progress` |

An event is completed when Jellyfin says that it is played, or when the position reaches the completion threshold of MiraMedia. See [streaming and playback](streaming-and-playback.md) for the threshold.

The local time is the later one of the progress time for the chosen file and the watched date of the title.

Jellyfin keeps position 0 and a new date after a start that stops early. The action "mark unplayed" removes the date, the play count, and the position, so the item has no play signal. For this reason, no event can tell that a user marked a title as unplayed, and no action deletes local state.

| ID | Requirement |
|---|---|
| REQ-VS-070 | A manual watched state must block every proposal to change the title, for progress and for the watched state. |
| REQ-VS-071 | An event with the same digest as the latest proposal of the same user and item must give `skip_no_op`. The checks for clock skew and for a manual watched state come first. While a write option is on, a proposal that this option would write and that was not applied must not count as the latest proposal. After a purge of the earlier proposal, the event can give a change proposal again. |
| REQ-VS-072 | A play count alone must not mark an event as completed. |
| REQ-VS-073 | An event without a remote date must not replace local state. Without local state, it can give a proposal, but the run must not apply it. |
| REQ-VS-074 | When local state exists, a remote date that is not more than 5 seconds newer must give `skip_local_newer`, unless one of the rules 1 to 5 in the table above applies first. |
| REQ-VS-076 | A run must store skips as proposal rows, except for `same_digest`. |
| REQ-VS-077 | A uniquely matched event with a playable file and a remote date more than 1 hour in the future must be stored in the quarantine as `clock_skew`, and must not be stored as a proposal. An event that fails the match or has no playable file keeps that quarantine reason. |

### Apply a proposal

`_apply_proposals` in `miramedia/viewing_sync/service.py` writes through `PlaybackService.import_play`. The same rules as for a local play apply, so a completed title can also leave the watchlists of the user. See [watchlists](watchlists.md).

| Option | Applied action | Effect |
|---|---|---|
| `apply_progress` | `upsert_progress` | Saves the position for the chosen file. |
| `apply_watched` | `set_derived_watched` | Saves completed progress, sets the derived watched state, and adds one play. |

| ID | Requirement |
|---|---|
| REQ-VS-110 | A run must apply only the actions of the options that are on. |
| REQ-VS-111 | The time of the written progress and the watched date must be the date of the play in Jellyfin, and never a later time than now. |
| REQ-VS-112 | The write must check the local progress again under the lock of the user. Local progress with the same or a newer time must stay. A write that runs again must thus change nothing. |
| REQ-VS-113 | An applied proposal must get `applied_at`. |
| REQ-VS-114 | A write that fails must not stop the other writes. The run must count it, log `viewing_sync_apply_failed`, and keep the cursor of that user, so that the next run reads the item again. |
| REQ-VS-115 | Each set of write options must have its own cursors. The first run with a new option must read all plays again. |

### Send plays

With `push_plays`, a run also writes the plays of MiraMedia into Jellyfin or Emby (`miramedia/viewing_sync/push.py`). It reads the watched states and the positions of a mapped user that are newer than the last push, and it reads the matching movies and the episodes of the matching shows from the server.

| Local state | Values that the run writes |
|---|---|
| Watched, with a date | Played, a play count of at least 1, position 0, and the date of the play |
| Position of 5 seconds or more | The position and the date of the play |

| ID | Requirement |
|---|---|
| REQ-VS-143 | A run must send plays only while `push_plays` is on. |
| REQ-VS-144 | The written date must be the date of the play in MiraMedia. The next read then finds the same date on both sides and changes nothing, so no loop can start. |
| REQ-VS-145 | A play on the server that is not more than 5 seconds older must stay. |
| REQ-VS-146 | A run must never mark a title as unplayed on the server, and must not send a state "unwatched" that a user set by hand. |
| REQ-VS-147 | A run must send at most 500 plays of a user. The next run continues with the later plays. |
| REQ-VS-148 | An error must keep the push position of that user, must count in `push_errors`, and must give the run the status `partial`. |
| REQ-VS-149 | A user that the run could not read, or with a failed local write, must get no push in that run. |

### Start a run with a message

The server can send a message after each play. The message starts a read. The poll stays and finds what a lost message missed.

- Jellyfin: the Webhook plugin sends the header `X-MiraMedia-Secret`.
- Emby: the notification "Webhooks" has no field for a header, so the secret is in the address (`?secret=`). The log removes the query of an address.

| ID | Requirement |
|---|---|
| REQ-VS-150 | The route must answer 404 without a configured secret or while viewing sync is off, and 401 for a wrong secret. It must compare the secret in constant time. |
| REQ-VS-151 | The route must not use the content of the message. A person who has the secret can thus only start a read, and cannot send a false play. |
| REQ-VS-152 | The run must start 30 seconds after the first message. Messages must not add a second run while one waits or runs. |
| REQ-VS-153 | The route must accept at most 120 messages in a minute from one address. |
| REQ-VS-154 | A secret must have 16 to 200 characters. |

### Quarantine reasons

| Reason | Cause |
|---|---|
| `unmapped_user` | The event has a user who is not in the user map. The run reads only mapped users, so this is a second check. |
| `missing_provider_ids` | The movie or the series has no provider ID. |
| `zero_matches` | No title or no episode fits, or the episode has no season number or no episode number. |
| `ambiguous_matches` | More than one title or episode fits. |
| `multi_episode` | The item covers more than one episode. |
| `no_playable_file` | The title has no imported file. |
| `clock_skew` | The remote date is more than 1 hour in the future. |

A quarantine row is a report. No code retries it or resolves it.

### Move the cursor

The cursor of a user is the newest last played date that a run read for that user.

| ID | Requirement |
|---|---|
| REQ-VS-080 | Each Jellyfin user must have an independent cursor. |
| REQ-VS-081 | A user without a cursor must get a full read. |
| REQ-VS-082 | When the run reaches the cursor step, the cursor of each user with a successful read and without a failed write must move to the newest valid last played date of the movies and episodes that the run read. The service does not compare this date with the stored cursor. An error that stops the run before that step must not move a cursor. |
| REQ-VS-083 | A date more than 1 hour in the future must not move the cursor. The check uses the time at the start of the read. |
| REQ-VS-084 | A read that returns no valid date must not change the cursor. |
| REQ-VS-085 | A failed read of a user must not move the cursor of that user. |
| REQ-VS-086 | A user who is missing in Jellyfin must keep the cursor. |
| REQ-VS-087 | A quarantined event with a valid date must still move the cursor. |
| REQ-VS-088 | A stored cursor more than 1 hour in the future must count as no cursor. |

The consequence of REQ-VS-087 is that a quarantined item returns only when its last played date is not older than 1 day before the cursor. A fix of the provider IDs in Jellyfin does not bring the item back on its own.

### Report failures

| Failure | Run status | Effect |
|---|---|---|
| Any error during the item read of one user | `partial`, or `error` when no user could be read | The run stores the results of the other users and moves their cursors. The counter `errors` goes up by 1 for each failed user. |
| An error during the start or the user list | `error` | The run stores no events. `error_redacted` holds the reason. |
| An error in the process step | `error` | See "Failure handling and invariants". |
| An error during the write of one item | `partial` | The counter `apply_errors` goes up by 1. |
| A mapped user is missing | `partial`, or `error` when no mapped user exists in Jellyfin | The counter `users_missing` goes up by 1. |

| ID | Requirement |
|---|---|
| REQ-VS-090 | An error during the item read of one user must not stop the read of the other users. |
| REQ-VS-091 | A run with a missing user, a failed user, or a failed write must not have the status `success`. `error_redacted` must tell the operator what failed, with the reason of the first failed user. |
| REQ-VS-092 | The service must remove the API key, authorization values, and token values from the error text and the tracebacks that it stores or logs. It must remove an authorization value up to the end of the line, and it must also remove quoted values. |
| REQ-VS-093 | The service must log one `viewing_sync_summary` line for each run. A run whose final status write fails has no summary line. |

### Counters of a run

`metrics` holds these keys (`ViewingSyncMetrics` in `miramedia/viewing_sync/schemas.py`):

| Group | Keys |
|---|---|
| Users | `users_mapped`, `users_seen`, `users_missing` |
| Items | `items_seen`, `items_with_play_signal`, `unique_matches` |
| Match failures | `ambiguous_count`, `unmatched_with_ids`, `unmatched_without_ids`, `multi_episode_quarantine`, `quarantine_count` |
| Skips | `manual_block_count`, `skipped_local_newer`, `skipped_noise_floor`, `skipped_no_op` |
| Proposed changes | `proposed_progress_upserts`, `proposed_watched_sets` |
| Writes | `applied`, `apply_errors`, `pushed`, `push_errors` |
| Errors | `errors` |

`miramedia/viewing_sync/metrics.py` also defines process counters for Prometheus: `viewing_sync_items_seen`, `viewing_sync_unique_matches`, `viewing_sync_quarantined`, `viewing_sync_poll_errors`, `viewing_sync_users_missing`, and `viewing_sync_user_fetch_errors`.

### Purge old records

| ID | Requirement |
|---|---|
| REQ-VS-100 | A purge must delete proposals and quarantine rows that are older than `retention_days`, in each table on its own. |
| REQ-VS-101 | A purge must not change a table that has at most `retention_min_rows` rows. |
| REQ-VS-102 | A purge must not run when `retention_days` is zero or negative. |
| REQ-VS-103 | A purge must run only inside a run that read Jellyfin without a run-level failure. |
| REQ-VS-104 | The daily clean-up must delete a run with all its rows 180 days after the start. See [data model](../data-model.md). |

## API

These routes are in `miramedia/viewing_sync/router.py`. All of them need a superuser, except the webhook.

| Method | Path | Token scope | Result |
|---|---|---|---|
| GET | `/api/v1/viewing-sync/runs` | `ops:read` | The last runs with status, counters, and error. `limit` 1 to 100, default 10. |
| GET | `/api/v1/viewing-sync/proposals` | `ops:read` | Proposals, newest first, with the email of the user and the name of the title. Filter `action`. |
| GET | `/api/v1/viewing-sync/quarantine` | `ops:read` | Items without a match, newest first. Filter `reason`. |
| GET | `/api/v1/viewing-sync/jellyfin-users` | `ops:read` | ID and name of each user of the configured Jellyfin server. |
| POST | `/api/v1/viewing-sync/run` | `library:write` | Puts a run in the queue. 202. |
| POST | `/api/v1/viewing-sync/webhook` | Public, with the webhook secret | Puts a run in the queue after a delay. 202. |

These routes are in `miramedia/viewing_sync/trakt/router.py`. They work on the account of the caller, and they need a browser session.

| Method | Path | Result |
|---|---|---|
| GET | `/api/v1/users/me/trakt` | `none`, `connected`, or `lost`, and the date of the connection. |
| POST | `/api/v1/users/me/trakt/code` | A code for the user. 409 when Trakt is off. |
| POST | `/api/v1/users/me/trakt/check` | The state of the connection. `none` while Trakt waits for the user. 400 when the code is refused or too old. |
| DELETE | `/api/v1/users/me/trakt` | Ends the connection. 204. |

| ID | Requirement |
|---|---|
| REQ-VS-120 | Only a superuser must have access to the routes for the runs and their results. |
| REQ-VS-121 | The proposal and quarantine lists must have pages of at most 200 rows and the total in `X-Total-Count`. |
| REQ-VS-122 | A failed request to Jellyfin must give 502 with a reason that contains no API key. |
| REQ-VS-123 | The run route must answer 409 when viewing sync is off. |
| REQ-VS-155 | No route must return a token of Trakt. The code and the check must accept 30 requests in a minute for each user. |

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `jellyfin_viewing_state_dry_run_task` | background | From `poll_interval_minutes`. Default hourly (`0 */1 * * *`) | Do a run | A repeated write changes nothing, because its date is not newer than the local state. An interrupted run does not move the cursors, so the next run reads the same items again. |

The name of the task is from the time before the write options. A new name would leave jobs of the old name in the queue.

Schedule rules in `miramedia/scheduler.py` (`get_dynamic_schedule_targets`):

- A value below 1 becomes 1.
- A value below 60 gives a cron expression in minutes.
- A value of 60 or more gives whole hours and drops the rest. For example, 90 minutes gives a run every hour.
- The schedule exists also when viewing sync is off. The task then stops at once.

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[viewing_sync] enabled` | `false` | Allows the runs. |
| `[viewing_sync] poll_interval_minutes` | `60` | Time between runs. |
| `[viewing_sync] apply_progress` | `false` | Writes playback positions into MiraMedia. |
| `[viewing_sync] apply_watched` | `false` | Writes derived watched states into MiraMedia. |
| `[viewing_sync] push_plays` | `false` | Writes the plays of MiraMedia into Jellyfin or Emby. |
| `[viewing_sync] retention_days` | `14` | Age limit of proposals and quarantine rows. |
| `[viewing_sync] retention_min_rows` | `5000` | Row count at or below which the purge skips a table. |
| `[viewing_sync.jellyfin] server` | `jellyfin` | `jellyfin` or `emby`. |
| `[viewing_sync.jellyfin] url` | empty | Base URL of Jellyfin. `config.example.toml` shows `http://jellyfin:8096`. |
| `[viewing_sync.jellyfin] api_key` | empty | Jellyfin API key. |
| `[viewing_sync.jellyfin] allow_private_network` | `true` | Allows private and loopback addresses. |
| `[viewing_sync.jellyfin] allow_insecure_transport` | `true` | Allows `http://`. |
| `[viewing_sync.jellyfin] timeout_seconds` | `30` | Timeout of a Jellyfin request. |
| `[viewing_sync.jellyfin] webhook_secret` | empty | Secret of the message that starts a run. Empty turns the route off. |
| `[viewing_sync.jellyfin] user_map` | empty | Map of Jellyfin user IDs to MiraMedia user IDs. |
| `[viewing_sync.trakt] client_id` | empty | Client ID of a Trakt application. Empty turns Trakt off. |

The section is a runtime settings section. A change applies to the next run. See [configuration](../configuration.md).

## User interface

The tab "Viewing Sync" of the Settings page (`web/src/app/(dashboard)/dashboard/system/settings/tabs/viewing-sync-tab.tsx`) has the switch, the write options, the connection with a test, the option to send plays, the webhook, the Trakt client ID, and the map of the users. It has no field for `timeout_seconds` and `retention_min_rows`.

The card "Results" (`viewing-sync-results.tsx`) shows the last run of each connector, the proposals, and the items without a match.

The card "Trakt" in My Account (`web/src/components/account/trakt-account.tsx`) connects and disconnects the account of the user. It asks for the result until the code is too old.

| ID | Requirement |
|---|---|
| REQ-VS-130 | The page must say that with both options for writes into MiraMedia off a run changes nothing in MiraMedia. |
| REQ-VS-131 | A proposal must show if it was written, is a proposal only, or needs no change. |
| REQ-VS-132 | "Load users" and "Run now" must wait until the changes are saved, because the server uses the saved settings. |
| REQ-VS-133 | A mapped user that Jellyfin does not have must stay in the list, so that the operator can remove it. |

The system logs show the log lines of a run. The Status page shows the schedule of the task. See [system](system.md).

## Failure handling and invariants

- With both write options off, the playback state is the same before and after a run.
- A run never guesses. An unclear match always goes to the quarantine.
- A crash after the start leaves a run with the status `running`. The first run that starts at least 6 hours later sets it to `error`.
- A crash before the cursor step does not move the cursors. The next run reads the items again.
- A database error in the process step can also make the final status write fail. The task then rolls back, and the run stays `running`.
- The task catches every error of the service, rolls back, and logs it. A failed run does not fail the task.
- When viewing sync is turned off, the stored rows stay. Imported progress and watched states also stay.
- A deleted MiraMedia user, title, or file does not remove the proposals that name it.

## Security

- The API key comes from the configuration. The service removes it from an error text before it stores or logs the text.
- The Jellyfin URL passes the outbound address rules. `allow_private_network` and `allow_insecure_transport` are on by default, because Jellyfin is usually on the same local network.
- The database holds the Trakt tokens in clear text, because Trakt needs the real values. No route returns them.
- Only a superuser can read the results, because they show the viewing history of other users.
- An imported play can make a title a [prune](prune.md) candidate. The waiting time of prune starts at the import, not at the date of the play.
- The tables hold the viewing history of mapped users and the titles of quarantined items. A person with database access can read them.
- The tables do not hold Jellyfin file paths.
- Jellyfin and Emby have no read-only API keys. The client writes only through the user data of a mapped user, and only while `push_plays` is on.

## Tests

| Topic | Files |
|---|---|
| Client, pages, retries, redaction | `tests/test_jellyfin_viewing_client.py` |
| Title match | `tests/test_viewing_sync_matcher.py` |
| Proposal rules | `tests/test_viewing_sync_proposal.py` |
| Batches, digests, file choice, package boundary | `tests/test_viewing_sync_repository.py` |
| Run flow, cursors, user failures, no playback writes | `tests/test_viewing_sync_service.py` |
| Writes, repeated writes, manual states, and cursors on PostgreSQL | `tests/integration/test_viewing_sync_apply.py` |
| Push on PostgreSQL | `tests/integration/test_viewing_sync_push.py` |
| Trakt client | `tests/test_trakt_client.py` |
| Trakt connection and import on PostgreSQL | `tests/integration/test_trakt_sync.py`, `web/src/components/account/trakt-account.test.tsx` |
| Routes | `tests/test_viewing_sync_router.py` |
| Message that starts a run | `tests/test_viewing_sync_webhook.py` |
| Settings tab and results | `web/src/app/(dashboard)/dashboard/system/settings/tabs/viewing-sync-tab.test.ts`, `web/e2e/viewing-sync.spec.ts` |
| Task registration and default | `tests/test_viewing_sync_scheduler.py` |

Test gaps:

- No test uses a recorded response of a real Jellyfin, Emby, or Trakt server.
- No test runs `purge_stale_rows`. The service tests replace it with a mock.

## Known gaps

Limits:

- A title that a user marks as unplayed in Jellyfin stays watched in MiraMedia. Jellyfin sends no date for this change.
- A change that does not give Jellyfin a newer last played date can stay invisible after the first full read, because of the cursor.
- `ViewingSyncProposal.created_at` in `miramedia/viewing_sync/models.py` uses the start time of the transaction. When two items of one Jellyfin user belong to one title, both proposals have the same time.
- Two copies of a title in Jellyfin give two events for one MiraMedia title. The newer play wins.
- The Prometheus counters live in the process that runs the task. The dedicated scheduler process has no HTTP server, so nothing can read its counters.
- A message that arrives while a run reads the server does not start a second run. The next poll finds that play.
- A user can watch a title and start it again before the first push. Then only the new position goes to the server.
- A Trakt history of more than 50,000 plays gives an error.

Differences from the design:

- The design says that the played flag of Jellyfin must not force the completed flag when the duration is known. The code treats the played flag as completed at any position. Plan 595 (local plan) made this change on purpose, and `tests/test_viewing_sync_proposal.py` covers it.

## Future direction

No item is planned. Plex stays out, because each Plex user needs an own token and its webhooks have no signature.
