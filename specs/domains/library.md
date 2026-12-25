# Library

| Field | Value |
|---|---|
| Status | Current |
| Code | `miramedia/shows/`, `miramedia/movies/`, `miramedia/upcoming/`, `miramedia/media_service.py`, `miramedia/media_state.py`, `miramedia/media_status.py`, `miramedia/media_filters.py`, `miramedia/media_inventory.py`, `miramedia/media_mutation_lock.py`, `miramedia/media_paths.py`, `miramedia/media_preferences.py`, `miramedia/search_text.py`, `miramedia/file_status.py`, `miramedia/naming.py`, `miramedia/naming_defaults.py` |
| API prefix | `/api/v1/shows`, `/api/v1/seasons`, `/api/v1/episodes`, `/api/v1/movies` |
| Baseline | Version 1.2.0, `main` at `0933aa11` plus uncommitted working tree changes |

## Purpose

The library holds the shows and movies that the server manages.
It stores their metadata, their user preferences, and one row for each media file.
It also decides where a title lives on disk, what its files are called, and which titles the server searches for without a user.

## Scope and ownership

This domain owns:

- The show, season, episode, and movie records and their file records.
- Adding a title, refreshing its metadata, changing its preferences, and deleting it.
- Library assignment, the move between libraries, and folder and file names.
- The skipped, wanted, and downloaded status rules.
- The continuous download sweep and the movie quality upgrade rules.
- The file location index `media_file_inventory` and the per-title media mutation lock.
- The query that selects upcoming episodes and movies.

This domain does not own:

| Subject | Owner |
|---|---|
| Metadata providers, provider cache, and posters | [Metadata](metadata.md) |
| Release search, scoring, and search titles | [Indexers](indexers.md) |
| Download clients, torrents, the deny list, and Diagnose | [Downloads](downloads.md) |
| Import triggers, retries, the import queue, and the library watcher | [Imports](imports.md) |
| Subtitle search and subtitle records | [Subtitles](subtitles.md) |
| Expiry policy and candidate selection | [Prune](prune.md) |
| Requests that lead to an added title | [Requests](requests.md) |
| The Upcoming route and its page | [Watchlists](watchlists.md) |
| Playback and watch state | [Streaming and playback](streaming-and-playback.md) |

## Concepts

| Term | Meaning |
|---|---|
| Title | One show or one movie. |
| Library | A named root directory for shows or for movies. |
| Default library | The library with the name `Default` or an empty name. It uses `show_directory` or `movie_directory`. |
| Title directory | The folder of one title inside its library root. |
| Specials | Season 0 of a show. |
| File row | One row in `episode_file` or `movie_file`. The row can exist before the file is on disk. |
| Naming slot | The combination of quality, codec, variant, and extra. One episode or movie has at most one file row for each slot. |
| Variant | Text that a user enters to tell two copies apart, for example `director-cut`. |
| Extra | A number that the server adds when two files need the same naming slot. |
| Continuous download | The setting that lets the server search for missing media on a schedule. |
| Quality upgrade | A search for a better copy of a movie that is already in the library. |
| Backoff | A time before which a sweep does not try the title again. |
| Deny list | The blocked source hashes that [Downloads](downloads.md) owns. |

## Data model

The full column list for each table is in [Data model](../data-model.md).
All primary keys are UUIDs.

### `show`

| Column group | Content and rules |
|---|---|
| `external_id`, `metadata_provider` | The provider identity. The pair is unique. |
| `imdb_id` | Optional IMDb id with an index. It is not unique. |
| `name`, `overview`, `year`, `ended`, `original_language` | Provider metadata. |
| `vote_average`, `content_rating`, `genres`, `cast` | Optional provider metadata. |
| `alternative_titles`, `custom_alternative_titles` | Provider titles and user titles, in separate JSON lists. |
| `library` | The library name. A new show has an empty string. |
| `preferred_quality`, `preferred_codec` | JSON list or null. Null uses the global setting. An empty list accepts each enabled option. |
| `subtitle_languages` | JSON list or null. Null uses the global setting. |
| `continuous_download` | True, false, or null. Null uses the global setting. |
| `skipped`, `prune_exempt` | User flags. Both default to false. |
| `last_metadata_check`, `metadata_failure_backoff_until`, `auto_download_backoff_until` | Sweep times. The two backoff columns have partial indexes. |
| `wanted_episode_count`, `downloaded_episode_count`, `list_progress_status` | Stored counters for the list. The status is `none`, `partial`, or `complete`. |

Indexes on `name` (trigram) and on `library` with `name` support the list.

### `season`

| Column group | Content and rules |
|---|---|
| `show_id` | The show. A deleted show deletes its seasons. |
| `number` | The season number. It is unique in the show. |
| `skipped` | The season skip flag. |

### `episode`

| Column group | Content and rules |
|---|---|
| `season_id` | The season. A deleted season deletes its episodes. |
| `number` | The episode number. It is unique in the season. |
| `title`, `overview` | Provider metadata. |
| `air_date`, `air_time` | Optional. The air time is for display in Upcoming. |
| `skipped`, `downloaded` | The skip flag and the stored download state. |

### `movie`

The table has the same identity, metadata, library, preference, flag, and backoff columns as `show`.
It has no `ended`, alternative title, or episode counter columns.
The `imdb_id` column of `movie` has no index.

| Additional column | Content and rules |
|---|---|
| `release_date` | Optional date. A future date stops the continuous download search. |
| `runtime` | Optional length in minutes. |
| `downloaded` | The stored download state for the list. |
| `quality_upgrades` | True, false, or null. Null uses the global setting. |
| `upgrade_until_quality` | Optional quality option name. Null uses the global setting. |

### `episode_file` and `movie_file`

The two tables have the same columns. Only the parent column differs.

| Column group | Content and rules |
|---|---|
| `episode_id` or `movie_id` | The parent. A deleted parent deletes the row. |
| `torrent_id` | The source torrent. The database sets it to null when the torrent row goes away. |
| `source_info_hash` | The source hash. It stays after the torrent row goes away. |
| `quality`, `codec`, `variant`, `extra` | The naming slot. It is unique for each parent. |
| `hdr`, `source` | Detected properties. They are not part of the slot. |
| `import_status`, `import_error`, `imported_at`, `last_attempt_at`, `attempt_count` | The import record. |
| `sha1` | Optional checksum. |

Quality is `uhd`, `fullhd`, `hd`, `sd`, or `unknown`.

### `media_file_inventory`

This table is an index of file paths. It is not the source of truth for the library.

| Column | Content and rules |
|---|---|
| `file_id`, `kind`, `language` | The lookup key. The three together are unique. `file_id` has no foreign key. |
| `path` | The absolute path. It is unique. |
| `size_bytes`, `mtime_ns` | The last known file size and change time. |
| `media_type`, `last_seen_at` | Diagnostic values. |

### Media status

The API derives this status for each title, season, and episode.

| State | Meaning | Next states | Changed by |
|---|---|---|---|
| `wanted` | The library does not have all of the media. | `downloaded`, `skipped` | Import success, or a skip action |
| `downloaded` | The library has the media. | `wanted`, `skipped` | File delete, new episodes, or a skip action |
| `skipped` | The user does not want the media. | `wanted`, `downloaded` | An action that clears the skip flag |

### File status

The API derives this status for each file row. The database does not store it.
The first rule that matches applies.

| Order | Condition | Status |
|---|---|---|
| 1 | The file is on disk. | `imported` |
| 2 | The stored outcome is `imported`. | `removed` |
| 3 | The row has no torrent. | `orphaned` |
| 4 | All files of the torrent are imported. | `removed` |
| 5 | No earlier rule matches. | `queued` |

### Import outcome

| State | Meaning | Next states | Changed by |
|---|---|---|---|
| `pending` | No import has finished. | `imported`, `failed_no_match`, `failed_io`, `ambiguous` | An import attempt |
| `imported` | The import placed the file. | None in the import flow | File delete removes the row |
| `failed_no_match` | No source file matched the episode. | `imported`, `failed_io` | A new attempt or manual import |
| `failed_io` | A disk or download client error occurred. | `imported`, `failed_no_match`, `ambiguous` | A new attempt |
| `ambiguous` | More than one source file can be the movie. | `imported`, `failed_io` | A new attempt or manual import |

[Imports](imports.md) owns the retry times and the attempt limits.

## Behavior

### Search and recommendations

1. A signed-in user enters a name on the add page.
2. The server asks the enabled providers in the order TMDB, TVDB, Cinemeta, and TVMaze.
3. Movies do not use TVMaze.
4. The first provider that returns a result supplies the whole list.
5. The server marks each result that is already in the library.

| ID | Requirement |
|---|---|
| REQ-LIB-001 | The search must continue with the next provider when a provider raises `MetadataProviderUnavailableError` or returns no result. A TVDB outage does not raise this error. See [Metadata](metadata.md). |
| REQ-LIB-002 | The search must return status 503 when all enabled providers raise `MetadataProviderUnavailableError`. |
| REQ-LIB-003 | A result must have `added` set to true when its IMDb id or its provider id matches a library title. When a result has no IMDb id, the server gets the id from the provider, but compares it only with titles from the `native` provider. |
| REQ-LIB-004 | The server must cache recommendations for one hour. |
| REQ-LIB-005 | The recommendation cache must hold a maximum of 8 pages for each media type. |
| REQ-LIB-006 | The recommendation cache must share one provider call between concurrent requests for the same page. |
| REQ-LIB-007 | The server must calculate the `added` mark again for each recommendation response. |

### Add a title

1. The API checks the access rule and looks for the provider id and provider name.
2. If the title exists, the API returns the title.
3. If the title does not exist, the API starts `add_show_task` or `add_movie_task` and returns `status` as `queued`.
4. The task gets the metadata from the provider.
5. The task looks for a title with the same IMDb id. If it finds one, it uses that title.
6. The task saves the title. For a show, it saves all seasons and episodes.
7. The task releases the database session and downloads the poster.
8. The task starts a continuous download run for the title when the setting is on.

[Requests](requests.md) and [Imports](imports.md) also use the add service, without the API queue step.

| ID | Requirement |
|---|---|
| REQ-LIB-010 | A superuser must be able to add a title at all times. |
| REQ-LIB-011 | While requests are enabled, a regular user must get 403 from the direct add routes. |
| REQ-LIB-012 | The API must return status 403 when the add access rule rejects the user. |
| REQ-LIB-013 | An add call for a known provider id must return the title that exists. |
| REQ-LIB-014 | The add task must use the title that exists when a library title already has the same IMDb id. Two concurrent adds of one title through different providers can still create two titles. |
| REQ-LIB-015 | The add task must set the skip flag on season 0 when `download_specials` is false. |
| REQ-LIB-016 | A poster failure must not cause the add task to fail. |
| REQ-LIB-017 | The add task must not hold a database session during the provider call or the poster download. |
| REQ-LIB-018 | A failed add task must write a log entry and create a notification that names the external id. |

### List, filter, and sort

The list uses stored counters and flags. It does not read the disk.

| ID | Requirement |
|---|---|
| REQ-LIB-020 | The list must return 100 titles when the caller gives no limit. |
| REQ-LIB-021 | The list must reject a limit below 1 or above 500 with status 422. |
| REQ-LIB-022 | The list must return the total number of matches in the `X-Total-Count` header. |
| REQ-LIB-023 | The text filter must match any part of the title name without regard to letter case. It removes the outer spaces of the text. The characters `%` and `_` in the text are wildcards. |
| REQ-LIB-024 | The list must support include and exclude filters for library, genre, and decade. |
| REQ-LIB-025 | An exclude filter for genre or decade must keep titles that have no value for that field. |
| REQ-LIB-026 | The list must support sort by name, year, and rating in both directions. |
| REQ-LIB-027 | A sort by year or rating must put titles without a value last. |
| REQ-LIB-028 | The show list must support filters for progress status and for airing state. |
| REQ-LIB-029 | The movie list must support a filter for downloaded and not downloaded. |

The facet routes return the libraries, genres, and decades that the titles use.
Each process caches the facets for 300 seconds.

### Status and availability

The detail page scans the title directory.
The episode status uses a scan cache with a lifetime of 30 seconds. The movie status and the file lists do not use the cache.
An episode is downloaded on the detail page when it has a file row and its season folder has a video with the `SxxEyy` token.
A video has the extension `.mkv`, `.mp4`, `.avi`, or `.mov`.
A movie is downloaded on the detail page when the name of one of its file rows matches a video in the movie folder.

`refresh_media_state` writes the stored state that the list uses.
It reads only the database.
It runs after an import, a file delete, and a season delete.
The optional library watcher in [Imports](imports.md) also runs it for all titles.

| ID | Requirement |
|---|---|
| REQ-LIB-030 | Skipped must have priority over downloaded, and downloaded must have priority over wanted, for an episode. |
| REQ-LIB-031 | The detail status of a season must be `downloaded` only when each episode is downloaded or skipped and one or more episodes are downloaded. |
| REQ-LIB-032 | The detail status of a season must be `skipped` when all of its episodes are skipped. |
| REQ-LIB-033 | The detail status of a season without episodes must be `wanted` when its skip flag is false. |
| REQ-LIB-034 | The detail status of a show must apply the rules of REQ-LIB-031 to REQ-LIB-033 to its seasons. |
| REQ-LIB-035 | The stored progress must be `complete` when the wanted count is above 0 and equals the downloaded count. |
| REQ-LIB-036 | The stored progress must be `partial` when one or more wanted episodes, but not all, are downloaded. |
| REQ-LIB-037 | The wanted count must not include skipped episodes. |
| REQ-LIB-038 | The server must list the files of the detail disk scan outside the event loop. The check that finds the title folder and the season folder runs on the event loop. |

### Skip flags

| ID | Requirement |
|---|---|
| REQ-LIB-040 | A skip change on a show must change only the flag of the show. |
| REQ-LIB-041 | A skip change on a season must set the season flag and the flag of each episode that is not downloaded. |
| REQ-LIB-042 | A skip change on a season must not change the flag of a downloaded episode. |
| REQ-LIB-043 | When a user clears the skip flag of an episode, the server must also clear the flag of its season. |
| REQ-LIB-044 | When a user clears the skip flag of an episode, the server must not change the other episodes. |

### Metadata refresh

The scheduled refresh does these steps for shows and for movies:

1. It selects the titles whose last check is older than `check_interval_hours` and whose failure backoff is over.
2. It loads the titles in batches of 200, with the oldest check first.
3. It gets new metadata for each title in its own session.
4. It writes the check time. After a failure, it also writes a failure backoff.
5. After all titles, it starts one continuous download run.

A superuser can also refresh one title.
The manual refresh does not read the provider cache.
It uses the original provider.
If that provider is not available, it looks for the title by IMDb id in the enabled providers.
If that fails, it looks for an exact name with the same year.

| ID | Requirement |
|---|---|
| REQ-LIB-050 | An error for one title must not stop the scheduled refresh of the other titles. |
| REQ-LIB-051 | A failed scheduled refresh must set a backoff of `failure_backoff_hours`, with a minimum of one hour. |
| REQ-LIB-052 | A successful scheduled refresh must clear the failure backoff. |
| REQ-LIB-053 | A manual refresh must return status 400 when the original provider is not available and no enabled provider can supply the title. An error in the data request of a title that a provider found stops the refresh with that error instead. |
| REQ-LIB-054 | A refresh must match seasons and episodes by number. |
| REQ-LIB-055 | A refresh must not delete a season or an episode. |
| REQ-LIB-056 | A refresh must keep the stored episode value when the provider returns no value. |
| REQ-LIB-057 | A new episode in a known season must take the skip flag of the season. |
| REQ-LIB-058 | A new season must be skipped when continuous download was off for the show before the refresh. A refresh that turns continuous download off does not skip the new seasons that it adds. |
| REQ-LIB-059 | A new season 0 must be skipped when `download_specials` is false. |
| REQ-LIB-060 | A refresh must keep the skip flags, quality, codec, subtitle, library, and Keep forever values that a user set. |
| REQ-LIB-061 | A refresh must set `continuous_download` to false when the provider reports that the show ended. |
| REQ-LIB-062 | A show refresh must change the external id only when the metadata comes from the same provider. A movie refresh must not change the external id. |

### Libraries

Each media type has a default library and any number of named libraries.
A title with a library name that the configuration does not have uses the default root, and the server logs a warning.

The library route changes only the library name of a title. It does not move files.
The move route changes the library and moves the files.

The move does these steps:

1. It finds the source and target directories and compares them.
2. It links each source file into the target directory. If a link is not possible, it copies the file.
3. It changes the library name of the title.
4. It deletes the source directory when `delete_source` is true.

| ID | Requirement |
|---|---|
| REQ-LIB-070 | The move must return status 400 for a target library that the configuration does not have. |
| REQ-LIB-071 | The move must do nothing and report a reason when the stored library name of the title is the same as the target library name. |
| REQ-LIB-072 | The move must reject source and target directories that are the same directory or that contain one another. |
| REQ-LIB-073 | The move must change only the library name when the source directory does not exist. |
| REQ-LIB-074 | The move must keep the source files and the library name when one file fails. |
| REQ-LIB-075 | The move must report a source delete error and keep the new library name. |
| REQ-LIB-076 | The move must not hold a database session during the file work. |

When the file system reports no inode number, the move creates a temporary probe file to compare the two directories.
The result has the fields `moved`, `skipped`, `reason`, `errors`, `old_root`, `new_root`, and `library_changed`.

### Folder and file names

The five naming templates are in the `[misc.naming]` section.

| Template | Tokens |
|---|---|
| Show folder and movie folder | `title`, `year`, `provider_tag`, `imdb_id`, `provider`, `provider_id` |
| Season folder | `season_number`, `season_number_00` |
| Episode file | The folder tokens, `show_title`, `season_number`, `season_number_00`, `episode_number`, `episode_number_00`, `quality`, `codec`, `hdr`, `source`, `variant`, `extra`, `suffix` |
| Movie file | The folder tokens, `movie_title`, `quality`, `codec`, `hdr`, `source`, `variant`, `extra`, `suffix` |

The `provider_tag` token is `[imdb-tt0000001]` when the title has an IMDb id.
In other cases it is the provider name and id, for example `[tmdbid-123]`.
The `suffix` token has the quality label and a bracket with the codec, the variant, and the extra, for example `- 1080p [h265-director-cut]`.
The suffix does not contain the HDR or source value.

| ID | Requirement |
|---|---|
| REQ-LIB-080 | The server must use the default template and log a warning when a template has an unknown token or gives an empty name. It must use the default template without a warning when the template is empty. Some other template errors raise an exception. See Known gaps. |
| REQ-LIB-081 | The server must remove the characters `<>:"/\|?*` from each folder and file name. |
| REQ-LIB-082 | The season 0 folder must have the name `Specials` for each season template. |
| REQ-LIB-083 | A new title folder or season folder must use the configured template, except the season 0 folder. |
| REQ-LIB-084 | When the folder with the configured name does not exist, a read must also accept a title folder that uses the default template or the legacy provider tag, and a season folder that uses the default template. |
| REQ-LIB-085 | A read must accept a file name that uses the default template. |
| REQ-LIB-086 | A template change must not rename files that are in the library. A later scan or manual import of the same content can rename them to the new template. |
| REQ-LIB-087 | The server must keep the dots inside a name when it adds the file extension. It removes the dots and spaces at the start and at the end of each name. |

### Place an imported file

[Imports](imports.md) decides when an import runs and which source file it uses.
The show and movie services place the file:

1. The service finds the quality, codec, HDR, and source values from the media data and the file name.
2. The service selects the naming slot.
3. The service creates the folder and makes a hard link. If a link is not possible, it copies the file.
4. The service links the subtitles next to the video.
5. The service sets the file row to `imported`.
6. The service runs a subtitle search and a Bazarr notification.
7. The service refreshes the stored state and clears the scan cache.

| ID | Requirement |
|---|---|
| REQ-LIB-090 | The service must add an `extra` number, from 2, when the naming slot is in use by another file. |
| REQ-LIB-091 | A failed subtitle search or Bazarr notification must not change the import result. |
| REQ-LIB-092 | A movie import from a torrent or a directory must ignore videos below 100 MiB when one or more videos have at least 100 MiB. A manual import of a selected file has no size limit. |
| REQ-LIB-093 | A movie import from a torrent must set `ambiguous` when the second largest remaining video is at least 80 percent of the size of the largest video. A movie import from a directory imports each remaining video. |
| REQ-LIB-094 | A file row that failed and has no torrent must become `imported` when the server finds its file on disk. |

### File location index

Playback and encodes use `find_inventory_path` to find a file without a folder scan.
The Bazarr routes read only the file sizes from the table (`miramedia/subtitles/arr_shim/shim_paths.py`).

| ID | Requirement |
|---|---|
| REQ-LIB-100 | A lookup must delete the index row and return no path when the file does not exist. |
| REQ-LIB-101 | A lookup must update the size and the change time when they differ from the file. |
| REQ-LIB-102 | A write must not create an index row for a file that the server cannot read. |
| REQ-LIB-103 | A write must reuse the index row that already has the same path. |

### Delete a title

1. The server records the torrents of the title.
2. If `delete_files_on_disk` is true, the server deletes the title directory.
3. The server deletes the title. The database deletes its seasons, episodes, and file rows.
4. The server removes each recorded torrent that has no other file row. It also deletes the downloaded data of that torrent.

| ID | Requirement |
|---|---|
| REQ-LIB-110 | A title delete must keep the title directory when `delete_files_on_disk` is false. |
| REQ-LIB-111 | A show delete must stop before the database change when the directory delete fails. |
| REQ-LIB-112 | A movie delete must log a directory delete failure and continue. |
| REQ-LIB-113 | A title delete must keep a torrent that has a file row for another title. |
| REQ-LIB-114 | A title delete must remove an unlinked torrent even when `delete_files_on_disk` is false. |

### Delete a file or a season

A file delete removes one file row.
By default it also deletes the video and each file with the same name stem, which includes the subtitles.

| ID | Requirement |
|---|---|
| REQ-LIB-120 | A file delete must return status 204 when the file row does not exist. |
| REQ-LIB-121 | A file delete must keep the disk files when `delete_from_disk` is false. |
| REQ-LIB-122 | A file delete must add the source hash to the deny list when `block_source` is true and the file row has a source hash. |
| REQ-LIB-123 | A file delete must remove the source torrent when no other file row uses it. |
| REQ-LIB-124 | A file delete for prune must raise an error when a disk delete fails. |
| REQ-LIB-125 | A file delete from a user must log a disk delete failure and continue. |
| REQ-LIB-126 | A season delete must delete the season folder when `delete_from_disk` is true. |
| REQ-LIB-127 | A season delete must set the skip flag on all episodes of the season. |

A season delete keeps the season, episode, and file rows.

### Preferences

| ID | Requirement |
|---|---|
| REQ-LIB-130 | A null quality or codec preference must use the global setting. |
| REQ-LIB-131 | An empty quality or codec preference must accept each enabled option and add no score for it. A release that matches no enabled option is still rejected. |
| REQ-LIB-132 | The API must return status 400 for a quality or codec name that is not enabled. |
| REQ-LIB-133 | The server must remove disabled option names from all titles at startup and after a settings change. |
| REQ-LIB-134 | The server must set a preference to null when the cleanup removes its last name. |

The `prune_exempt` flag has the label "Keep forever" in the user interface. [Prune](prune.md) reads it.

### Alternative titles

A show can have titles from the provider and titles from the user.
[Indexers](indexers.md) defines how a search uses them.

| ID | Requirement |
|---|---|
| REQ-LIB-140 | A show must accept a maximum of 10 user titles. |
| REQ-LIB-141 | Each user title must have 1 to 200 characters. |
| REQ-LIB-142 | The API must return status 400 for a user title that is only the first words of the show name. |
| REQ-LIB-143 | The server must drop duplicate titles, the show name, and titles with fewer than 2 characters after normalization. |
| REQ-LIB-144 | A metadata refresh must not change the user titles. |

### Continuous download for shows

The sweep selects each show that is not skipped and that has continuous download on.
An override on the show has priority over the global setting.

1. The sweep stops for a show that is in backoff or has a torrent with files that are not imported.
2. It finds the missing episodes that are not skipped, have no file row, and have no future air date.
3. It does not go past the latest season that has an aired episode. If no regular season has one, it stops after the first regular season.
4. It tries a season pack first when more than half of the episodes of a regular season are missing.
5. In other cases it searches for each episode.
6. It starts the first candidate that is safe to download and creates a notification.

| ID | Requirement |
|---|---|
| REQ-LIB-150 | The sweep must start a maximum of 5 downloads for one show in one run. |
| REQ-LIB-151 | The sweep must skip a show that has an active download. |
| REQ-LIB-152 | The sweep must not search for an episode with a future air date. |
| REQ-LIB-153 | The sweep must not search for an episode that has a file row. |
| REQ-LIB-154 | The sweep must not start a release that is on the deny list. |
| REQ-LIB-155 | The sweep must set a backoff when no download starts and the search screen drops all candidates. The screen drops magnet links on the deny list and release names that advertise an executable file. A rejection after the screen does not set a backoff. |
| REQ-LIB-156 | The backoff must be two times the sweep interval, with a minimum of 12 hours. |
| REQ-LIB-157 | The sweep must clear the backoff when a download starts. |
| REQ-LIB-158 | An overlapping run for the same title in the same process must skip the title. |
| REQ-LIB-159 | An error for one title must not stop the sweep of the other titles. |
| REQ-LIB-160 | A request for one season must limit the search to that season. |

A search for a special uses the show name and the title of the special.
The release name must contain at least 60 percent of the title words that are not in the show name.

### Continuous download for movies

| ID | Requirement |
|---|---|
| REQ-LIB-165 | The sweep must not search for a movie with a future release date. |
| REQ-LIB-166 | The sweep must not search for a movie that has a file row with a torrent. |
| REQ-LIB-167 | The sweep must not search for a downloaded movie when quality upgrades are off. |
| REQ-LIB-168 | The sweep must start a maximum of one download for one movie in one run. |
| REQ-LIB-169 | The sweep must drop a candidate when the movie already has a file row of that quality without a variant. |

The movie sweep uses the same backoff time and overlap rules as the show sweep.
It clears the backoff when one or more candidates remain after the filters, before a download starts.
A quality upgrade search does not set a backoff.

### Quality upgrades

Quality upgrades apply to movies only. They are off by default.
`miramedia/movies/quality_upgrades.py` compares qualities in this order, from best to worst: UHD, Full HD, HD, SD, unknown.
The server finds the cutoff from the first value that exists:

1. The `upgrade_until_quality` value of the movie.
2. The global `upgrade_until_quality` value.
3. The first enabled quality option.
4. Full HD.

[Downloads](downloads.md) describes how the download starts and how the import adds the second file.

| ID | Requirement |
|---|---|
| REQ-LIB-170 | The `quality_upgrades` value of a movie must have priority over the global value. |
| REQ-LIB-171 | The server must not search for an upgrade when no library file on the disk has a known quality. |
| REQ-LIB-172 | The server must not search for an upgrade when the library file meets the cutoff. |
| REQ-LIB-173 | An upgrade candidate must have a better quality than the best library file. |
| REQ-LIB-174 | An upgrade candidate must not have a better quality than the cutoff. |
| REQ-LIB-175 | An upgrade must keep the old file. Exception: when the movie file template gives both files the same name, the new file replaces the old file. See Known gaps. |
| REQ-LIB-176 | The server must create the notification "Quality upgrade started" when an upgrade starts. |

### Media mutation lock

The lock protects the files of one title from two operations that change them.
It is a PostgreSQL session lock on a separate connection.
The key comes from the media kind and the id of the movie or the episode. A show has one key for each episode.
The routes for a delete or a move use `mutate_media_files`. The routes are movie delete, movie move, movie file delete, episode file delete, show delete, season delete, and show move.

| ID | Requirement |
|---|---|
| REQ-LIB-180 | Two owners must not hold the lock of the same title at the same time. |
| REQ-LIB-181 | A caller must be able to select a lock attempt that does not wait. |
| REQ-LIB-182 | The server must discard the connection when it cannot confirm the lock or the release. |
| REQ-LIB-202 | A delete or a move of a movie, show, season, or file must hold the locks of all its movies or episodes until the database commit. |
| REQ-LIB-203 | A delete or a move must read its rows again after it gets the locks. |
| REQ-LIB-204 | A delete or a move that waits more than 5 seconds must return 409 and must change nothing. The message must say that the files are in use, or that too many file operations are running. |
| REQ-LIB-205 | At most 4 delete or move operations must run at the same time in one process. |
| REQ-LIB-206 | The server must take the locks of several episodes in one fixed order, so that two operations do not wait for each other. |
| REQ-LIB-207 | A delete or a move that started must finish when the request is cancelled. |

Prune skips a title when the lock is in use. Encodes wait for the lock. A show without episodes has no lock.

### Shared path and text helpers

`miramedia/media_paths.py` gives the library roots for a media type and checks that a path is inside a root.
[Imports](imports.md) uses it.
`ecma_trim` in `miramedia/search_text.py` removes the same outer spaces as the browser and turns empty text into no text.
[System](system.md) and [Imports](imports.md) use it. The show and movie list does not use it.

| ID | Requirement |
|---|---|
| REQ-LIB-185 | The path check must resolve symbolic links before it compares a path with the library roots. |

### Upcoming

`miramedia/upcoming/` selects episodes by air date and movies by release date.
The route `/api/v1/watchlists/upcoming` calls it. [Watchlists](watchlists.md) owns the route and its access rule.

| ID | Requirement |
|---|---|
| REQ-LIB-190 | The window must start today and end 30 days later when the caller and the configuration give no other values. |
| REQ-LIB-191 | A window that the caller selects must have a maximum span of 366 days. The server does not limit the span of the configured default window. |
| REQ-LIB-192 | The result must have a maximum of 100 items. |
| REQ-LIB-193 | The result must not contain a skipped show, season, episode, or movie. |
| REQ-LIB-194 | The result must be in order of date, then title. |
| REQ-LIB-195 | The result must set `truncated` to true when the episode query or the movie query returns 100 rows, or when the two together have more than 100 items. |
| REQ-LIB-196 | When a query returns 100 rows, the result must drop the items on or after the last date of that query. It must keep the items of that date when no earlier item exists. |
| REQ-LIB-197 | The current date must use the configured timezone. |

### Diagnose

Diagnose explains one plain search and does not start a download.
It works for a movie, a regular season, or an episode of a regular season.
The route `/api/v1/torrents/acquisition-explanations` is part of [Downloads](downloads.md).
The show and movie services accept an observer in their search functions and pass it to the indexers.

| ID | Requirement |
|---|---|
| REQ-LIB-200 | The services must reject an observer together with a custom query. |
| REQ-LIB-201 | The show service must reject an observer for season 0. |

## API

Access values:

- "User" is any active and verified user.
- "Superuser" is an active and verified superuser.
- "Add rule" is REQ-LIB-010 and REQ-LIB-011.

All routes need an active user session, except that the movie list also accepts an API token.
The API returns status 404 for an unknown title, season, or episode, unless this specification gives another result.

### Shows

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/shows` | User | List shows with filters, sort, and pages. |
| POST | `/api/v1/shows` | Add rule | Add a show. Returns status 202. |
| GET | `/api/v1/shows/facets` | User | Get filter values. |
| GET | `/api/v1/shows/libraries` | User | Get the show libraries. |
| GET | `/api/v1/shows/recommended` | User | Get recommended shows. |
| GET | `/api/v1/shows/search` | User | Search the metadata providers. |
| GET | `/api/v1/shows/{show_id}` | User | Get one show with seasons and episodes. |
| DELETE | `/api/v1/shows/{show_id}` | Superuser | Delete a show. |
| GET | `/api/v1/shows/{show_id}/detail-bundle` | User | Get the data for the detail page in one call. |
| GET | `/api/v1/shows/{show_id}/torrents` | User | Get the torrents of a show. |
| POST | `/api/v1/shows/{show_id}/alternative-titles` | Superuser | Set the user titles. |
| POST | `/api/v1/shows/{show_id}/continuous-download` | Superuser | Set or clear the override. |
| POST | `/api/v1/shows/{show_id}/library` | Superuser | Change the library name only. |
| POST | `/api/v1/shows/{show_id}/metadata` | Superuser | Refresh the metadata now. |
| POST | `/api/v1/shows/{show_id}/move-library` | Superuser | Move the files to another library. |
| POST | `/api/v1/shows/{show_id}/preferred-codec` | Superuser | Set the codec preference. |
| POST | `/api/v1/shows/{show_id}/preferred-quality` | Superuser | Set the quality preference. |
| POST | `/api/v1/shows/{show_id}/prune-exempt` | Superuser | Set the Keep forever flag. |
| POST | `/api/v1/shows/{show_id}/skip` | Superuser | Set or clear the skip flag. |
| POST | `/api/v1/shows/{show_id}/subtitle-languages` | Superuser | Set the subtitle languages. |

### Seasons and episodes

| Method | Path | Access | Purpose |
|---|---|---|---|
| POST | `/api/v1/seasons/files/batch` | User | Get the files of 1 to 100 seasons. Errors are per season. |
| GET | `/api/v1/seasons/{season_id}` | User | Get one season. |
| DELETE | `/api/v1/seasons/{season_id}` | Superuser | Delete the season files and skip its episodes. |
| GET | `/api/v1/seasons/{season_id}/files` | User | Get the files of one season. |
| POST | `/api/v1/seasons/{season_id}/skip` | Superuser | Set or clear the skip flag. |
| GET | `/api/v1/episodes/count` | User | Get the number of episode file rows. |
| DELETE | `/api/v1/episodes/files/{file_id}` | Superuser | Delete one episode file. |
| POST | `/api/v1/episodes/{episode_id}/skip` | Superuser | Set or clear the skip flag. |

### Movies

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/movies` | User, or an API token with `library:read` | List movies with filters, sort, and pages. |
| POST | `/api/v1/movies` | Add rule | Add a movie. Returns status 201. |
| GET | `/api/v1/movies/facets` | User | Get filter values. |
| GET | `/api/v1/movies/libraries` | User | Get the movie libraries. |
| GET | `/api/v1/movies/lookup/{imdb_id}` | User | Get the overview, rating, and year for a search result. |
| GET | `/api/v1/movies/recommended` | User | Get recommended movies. |
| GET | `/api/v1/movies/search` | User | Search the metadata providers. |
| GET | `/api/v1/movies/{movie_id}` | User | Get one movie. |
| DELETE | `/api/v1/movies/{movie_id}` | Superuser | Delete a movie. |
| GET | `/api/v1/movies/{movie_id}/detail-bundle` | User | Get the data for the detail page in one call. |
| GET | `/api/v1/movies/{movie_id}/files` | User | Get the files of a movie. |
| DELETE | `/api/v1/movies/{movie_id}/files/{file_id}` | Superuser | Delete one movie file. |
| GET | `/api/v1/movies/{movie_id}/torrents` | User | Get the torrents of a movie. |
| POST | `/api/v1/movies/{movie_id}/continuous-download` | Superuser | Set or clear the override. |
| POST | `/api/v1/movies/{movie_id}/library` | Superuser | Change the library name only. |
| POST | `/api/v1/movies/{movie_id}/metadata` | Superuser | Refresh the metadata now. |
| POST | `/api/v1/movies/{movie_id}/move-library` | Superuser | Move the files to another library. |
| POST | `/api/v1/movies/{movie_id}/preferred-codec` | Superuser | Set the codec preference. |
| POST | `/api/v1/movies/{movie_id}/preferred-quality` | Superuser | Set the quality preference. |
| POST | `/api/v1/movies/{movie_id}/prune-exempt` | Superuser | Set the Keep forever flag. |
| POST | `/api/v1/movies/{movie_id}/skip` | Superuser | Set or clear the skip flag. |
| POST | `/api/v1/movies/{movie_id}/subtitle-languages` | Superuser | Set the subtitle languages. |

## Background tasks

See [Background jobs](../background-jobs.md) for lanes and recovery.

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `add_show_task` | Interactive | On demand | Add one show. | The IMDb check and the unique provider key prevent a second row. |
| `add_movie_task` | Interactive | On demand | Add one movie. | The IMDb check and the unique provider key prevent a second row. |
| `update_all_shows_metadata_task` | Background | `0 0 * * 1` | Refresh the shows that are due, then run the show sweep. | A refreshed show is not due again. The refresh writes the same values. |
| `update_all_movies_metadata_task` | Background | `0 0 * * 1` | Refresh the movies that are due, then run the movie sweep. | A refreshed movie is not due again. The refresh writes the same values. |
| `auto_download_missing_episodes_task` | Background | `0 */N * * *` | Search for missing episodes. | A started download creates file rows, and the next run skips those episodes. |
| `auto_download_missing_movies_task` | Background | `0 */N * * *` | Search for missing movies and upgrades. | A started download creates a file row, and the next run skips that movie. |

`N` is `auto_download_interval_hours`.
`import_all_show_torrents_task` and `import_all_movie_torrents_task` run shared code in `miramedia/media_service.py`. [Imports](imports.md) owns them.

## Configuration

The default column shows the code default. `config.example.toml` uses `/data/shows` and `/data/movies`.
See [Configuration](../configuration.md) for the load order.

| Key | Default | Effect |
|---|---|---|
| `[misc] show_directory` | `data/shows` | The root of the default show library. |
| `[misc] movie_directory` | `data/movies` | The root of the default movie library. |
| `[[misc.show_libraries]]` | Empty list | Named show libraries. Each entry has `name` and `path`. |
| `[[misc.movie_libraries]]` | Empty list | Named movie libraries. Each entry has `name` and `path`. |
| `[misc.naming] show_folder_format` | `{title} ({year}) {provider_tag}` | The show folder name. |
| `[misc.naming] movie_folder_format` | `{title} ({year}) {provider_tag}` | The movie folder name. |
| `[misc.naming] season_folder_format` | `Season {season_number}` | The season folder name. |
| `[misc.naming] episode_file_format` | `{show_title} S{season_number:02d}E{episode_number:02d}{suffix}` | The episode file name. |
| `[misc.naming] movie_file_format` | `{title} ({year}){suffix}` | The movie file name. |
| `[misc] continuous_download` | `true` | The global continuous download setting. |
| `[misc] auto_download_interval_hours` | `1` | The time between two sweeps. |
| `[misc] download_specials` | `false` | When false, the server skips season 0 of a new show. |
| `[misc] quality_upgrades` | `false` | The global movie quality upgrade setting. |
| `[misc] upgrade_until_quality` | Not set | The global upgrade cutoff. |
| `[metadata] check_interval_hours` | `24` | The minimum age of the last check before a scheduled refresh. |
| `[metadata] failure_backoff_hours` | `6` | The wait after a failed scheduled refresh. |
| `[watchlists.native] upcoming_default_past_days` | `0` | The days before today in the default Upcoming window. |
| `[watchlists.native] upcoming_default_future_days` | `30` | The days after today in the default Upcoming window. |

Other domains own these keys, which this domain also uses: `[misc] timezone`, `[misc] image_directory`, `[misc] cleanup_after_import`, `MIRAMEDIA_DISK_SCAN_CACHE_TTL` (30 seconds by default), and `MIRAMEDIA_LIBRARY_WATCHER`.

## User interface

See [Frontend](../frontend.md) for shared rules.

| Page | Path | Function |
|---|---|---|
| Shows | `/dashboard/shows` | A grid with search, sort, and filters. |
| Add show | `/dashboard/shows/add` | Recommendations and provider search. |
| Show detail | `/dashboard/shows/[showId]` | Metadata, seasons, episodes, files, subtitles, and torrents. |
| Season | `/dashboard/shows/[showId]/[seasonId]` | A redirect to the show. |
| Movies | `/dashboard/movies` | A grid with search, sort, and filters. |
| Add movie | `/dashboard/movies/add` | Recommendations and provider search. |
| Movie detail | `/dashboard/movies/[movieId]` | Metadata, files, subtitles, and torrents. |

- The grid has page sizes of 20, 50, 100, and 200. The default is 50.
- The library filter shows only when there is more than one library.
- The add page shows the add action only to superusers. Other users see a request action when requests are enabled.
- The settings sheet of a title has quality, codec, subtitle languages, continuous download, skip, Keep forever, library, and metadata refresh. A show also has alternative titles.
- The library control saves at once. "Move files" is a separate action.
- The season tree supports bulk actions for watched, unwatched, wanted, skipped, and delete.
- An episode delete in the page skips the episode and then deletes its files.
- The delete dialog of a title needs the typed word `delete`. It has one option, "Also delete files on disk".
- The delete dialog of one file can add the source torrent to the deny list.
- The torrent section is visible only to superusers. The page reads it each 5 seconds during a download.
- "Diagnose" is in the search dialog of a title.
- The Libraries tab in the settings has the roots, the named libraries, and the naming templates.

The main components are `web/src/components/shows/show-settings-sheet.tsx`, `web/src/components/movies/movie-settings-sheet.tsx`, `web/src/hooks/use-show-detail.ts`, and `web/src/hooks/use-media-preferences.ts`.

## Failure handling and invariants

- The pair of external id and provider is unique for shows and for movies.
- One episode or movie has at most one file row for each naming slot.
- The database is the source for titles and file rows. The disk is the source for the presence of a file on the detail page.
- The stored counters come from file rows, not from the disk.
- A failed move keeps the source files.
- A sweep releases its database session before it calls an indexer or a download client.
- A sweep uses a new session for each title in the metadata refresh.
- The scan cache can show a deleted episode file as downloaded for a maximum of 30 seconds with the default lifetime.
- An unknown token in a naming template does not stop an import, because the server uses the default template.

## Security

- All write routes need a superuser, except the add routes and their add rule.
- Only the movie list accepts an API token. No other route in this domain accepts one.
- The server removes path separators from each name before it builds a path.
- The path helper resolves symbolic links, so a link cannot take an import path out of the library roots.

See [Security](../security.md) and [Authentication](auth.md).

## Tests

This list comes from the test names. A full read of each test was not part of this specification.

| Topic | Tests |
|---|---|
| Add and search | `tests/test_added_status_annotation.py`, `tests/test_show_imdb_duplicate_lookup.py`, `tests/test_recommended_cache.py`, `tests/test_recommended_session_release.py` |
| List and filters | `tests/test_library_list_limits.py`, `tests/test_media_filters.py`, `tests/integration/test_show_movie_repositories.py` |
| Status and counters | `tests/test_media_state.py`, `tests/test_media_state_postgresql.py`, `tests/test_progress_status.py`, `tests/test_specials_skip_display.py`, `tests/test_season_skip_scan_hoist.py` |
| Metadata refresh | `tests/test_media_service_metadata.py`, `tests/test_show_metadata_refresh.py`, `tests/test_update_show_metadata_reconcile.py`, `tests/test_show_air_date_persistence.py`, `tests/test_bulk_episode_updates.py` |
| Libraries and names | `tests/test_move_media_library.py`, `tests/test_naming.py`, `tests/test_naming_label.py`, `tests/test_quality_naming.py` |
| Files and import | `tests/test_import_orchestration.py`, `tests/test_movie_import_orchestration.py`, `tests/test_season_files_batch.py`, `tests/test_media_inventory.py` |
| Delete | `tests/test_title_delete_session_lifetime.py`, `tests/test_prune_disk_delete.py`, `tests/test_source_torrent_blocking.py` |
| Continuous download | `tests/test_auto_download.py`, `tests/test_auto_download_id_impl.py`, `tests/test_auto_download_overlap_guard.py`, `tests/test_auto_download_sweep_candidates.py`, `tests/test_request_season_scope.py`, `tests/test_sweep_session_release.py` |
| Quality upgrades | `tests/test_movie_quality_upgrades.py` |
| Preferences and titles | `tests/test_preference_filter.py`, `tests/test_show_alternative_titles_router.py` |
| Lock | `tests/test_media_mutation_lock.py` |
| Upcoming | `tests/test_upcoming_library.py`, `tests/integration/test_upcoming_window_postgresql.py` |
| Diagnose | `tests/test_acquisition_explanation.py` |
| Browser code | `web/src/hooks/use-show-detail.test.tsx`, `web/src/hooks/use-media-preferences.test.tsx`, `web/src/components/library-combobox.test.tsx`, `web/src/components/move-library-button.test.tsx`, `web/src/components/add-media-search.test.tsx`, `web/src/components/shows/alternative-titles-field.test.tsx` |

Gaps:

- No test covers a season delete that removes the folder. `tests/test_bulk_episode_updates.py` covers the delete with `delete_from_disk` set to false.
- No test name covers the list counters after an add, a skip change, or a metadata refresh.
- No browser test in `web/e2e/` is specific to the library pages.

## Known gaps

### Status and counters

- `miramedia/shows/repository.py` does not store the rating, content rating, genres, or cast of a new show. They are empty until the first refresh.
- `miramedia/shows/service.py` does not refresh the stored counters after an add, a skip change, or a refresh that adds episodes. The list badge and status filter can be out of date.
- `miramedia/shows/service.py` looks for the `SxxEyy` token as part of a file name. Episode 10 also matches a file for episode 100.
- An episode file template without the `SxxEyy` token makes downloaded episodes look missing on the detail page and in the sweep.
- The list and the detail page can show different statuses. A show with only skipped seasons is wanted in the list and skipped on its page.
- `miramedia/shows/repository.py` counts file rows for `/api/v1/episodes/count`, not downloaded episodes.
- `miramedia/shows/service.py` and `miramedia/movies/service.py` check that the title and season folders exist on the event loop. A slow disk can block other requests.

### Libraries and names

- `miramedia/shows/repository.py` stores an empty library name for a new show, but a new movie has `Default`. The show filter does not list the default library.
- `miramedia/media_service.py` compares the stored name with the target name. A move of a new show to `Default` thus returns status 400, because the stored name is empty and the two directories are the same.
- `miramedia/shows/router.py` and `miramedia/movies/router.py` accept any library name on the library route.
- A refresh that changes the name, year, or IMDb id changes the expected folder name. The server does not rename the old folder and can fail to find it.
- A change from one custom template to another has the same effect. The read fallback covers only the default and legacy names.
- `miramedia/media_service.py` leaves linked files in the target directory after a failed move.
- `miramedia/config.py` accepts a movie file template without the `quality`, `extra`, and `suffix` tokens. A quality upgrade can then have the same name as the old file. With the same file extension, `import_file` in `miramedia/imports/files.py` replaces the old file, and two file rows name one file.
- `miramedia/naming.py` does not catch `TypeError` or `AttributeError` from a template. For example, `{year:04d}` raises an exception for a title without a year. An import then fails, and each page that reads the folder name fails.

### Delete

- `miramedia/shows/service.py` keeps the file rows after a season delete. The stored state still shows the episodes as downloaded.
- The season delete does not remove source torrents or clear the scan cache. It also holds the database session during the disk delete.
- File and title deletes do not clear the scan cache or remove `media_file_inventory` rows.
- `miramedia/movies/service.py` deletes the movie row when the directory delete fails, and the show service does not. The movie files then stay on disk without a title.
- Imports, metadata refreshes, and the change of the library name (`POST /{id}/library`) do not take the media mutation lock. They can overlap with prune, an encode, a delete, or a move.
- `miramedia/movies/service.py` does not check that a file row belongs to the movie in the path of the file delete route. A wrong movie id deletes the row of the other movie and leaves its file on the disk.

### Add, refresh, and sweep

- `miramedia/scheduler_tasks/media.py` handles an error type in the show add task that the repository does not raise. Two concurrent adds of one show can create a failure notification.
- No database rule makes the IMDb id unique. Two concurrent adds of one title through different providers can create two titles.
- A movie add returns status 201 when the task is only queued. A show add returns 202.
- A refresh of an ended show removes an explicit "on" override for continuous download. Missing old episodes then get no search.
- A manual refresh returns success when the provider returns no data, and it does not change the last check time.
- A failed scheduled refresh also writes the last check time. The next attempt thus also waits for `check_interval_hours`, and a shorter `failure_backoff_hours` has no effect.
- `miramedia/media_service.py` does not search for an episode with a failed file row or with a file that is gone from the disk.
- The movie sweep treats each file row with a torrent as active, even after the import. Quality upgrades thus depend on `cleanup_after_import`.
- `miramedia/upcoming/service.py` can cut the last date of a result. This occurs when each query returns fewer than 100 rows but the two together have more than 100 items.
- The sweep uses the timezone of the operating system for "today", not `[misc] timezone`.
- The API and the user interface cannot change `quality_upgrades` or `upgrade_until_quality` for one movie.
- `miramedia/movies/service.py` lists the torrent files on the event loop during an import. The show service uses a thread.

### List performance and search

- The facet cache can be out of date for 300 seconds after a change.
- The list text filter does not search alternative titles.
- `last_metadata_check` has no index.

### Documentation

- The guide `web/content/docs/configuration/paths-and-naming.mdx` does not have the `codec`, `hdr`, `source`, and `extra` tokens in its placeholder lists. The text below the lists uses the first three. The text also says that `variant` gives access to the codec, HDR, and source values. The `variant` token has only the text that the user entered.
- `web/content/docs/user-guide/managing-a-show.mdx` quotes the 409 message "An encode or another file operation is using these files. Try again when it is complete." The code sends "These files are in use, or too many file operations are running. Try again when they are complete."
- `config.example.toml` says that continuous download searches for upgrades. Quality upgrades have a separate setting.

## Future direction

Local plans are working files. A row with the status Planned has a design and approved or started work.

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-LIB-01 | Add settings, API fields, and page controls for movie quality upgrades. | Planned | Design 309 and Plan 469 (local plans) |
| FUT-LIB-02 | Add quality upgrades for episodes. | Planned | Design 309 and Plan 473 (local plans) |
| FUT-LIB-03 | Compare codec and HDR values in quality upgrades. | Candidate | Design 309 (local plan) |
| FUT-LIB-04 | Add smart collections. A user saves a filter of 1 to 32 rules, and all rules must match. A user can have 50 collections. | Candidate | Design 313 and Plan 364 (local plans) |
| FUT-LIB-05 | Search again for episodes with failed file rows or missing files. | Candidate | Plan 507 (local plan) |
| FUT-LIB-06 | Define the cleanup of the target directory after a failed move. | Candidate | Plan 214 (local plan) |
| FUT-LIB-07 | Add an index for `last_metadata_check`. | Candidate | Plan 489 (local plan) |
| FUT-LIB-08 | Split the show service into smaller modules. | Candidate | Plan 510 (local plan) |
| FUT-LIB-09 | Use one import pipeline for shows and movies. | Candidate | Plan 511 (local plan) |
| FUT-LIB-10 | Split the movie detail page into smaller components. | Candidate | Plan 501 (local plan) |
| FUT-LIB-11 | Let the movie sweep ignore the torrent link of a file that is already imported. | Candidate | Plan 456 (local plan) |
| FUT-LIB-12 | Accept API tokens on more library read routes. | Planned | Plans 470 and 516 (local plans) |
| FUT-LIB-13 | Limit library access for each user. | Candidate | Plan 513 (local plan) |

[Watchlists](watchlists.md) covers the calendar subscription. [Requests](requests.md) covers the discovery page. [Roadmap](../roadmap.md) gives the order of work.

### Open questions

- Can a season pack replace a season when some of its episodes already have a better quality?
- How does the server compare codec and HDR values with the quality order?
- Can an upgrade ever delete the old file?
- Must smart collections support quality rules, OR groups, or sharing?
- Must an ended show keep an explicit continuous download override?
