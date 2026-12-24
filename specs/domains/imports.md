# Imports

| | |
|---|---|
| Status | Implemented. The retry rule and the dotted-title rule describe uncommitted work in the working tree. |
| Code | `miramedia/imports/`, `miramedia/disk_scan.py`, `miramedia/disk_scan_cache.py`, `miramedia/library_watcher.py` |
| API prefix | `/api/v1/imports` |
| Baseline | Version 1.2.0 |

## Purpose

The imports domain moves finished downloads and existing folders into the library. It finds the media files, matches each file to an episode or a movie, gives the file its library name, and records the result.

It also gives the operator one place to recover. The Imports page lists files that need a decision, files that wait for a retry, and files that are done.

## Scope and ownership

This spec owns these parts:

- File discovery and safe archive extraction.
- The link step that puts a file into the library.
- The library scan and its suggested matches.
- The unified import queue, its order, and its search.
- The six import tables.
- The disk scan cache and the library watcher.

Other specs own these related parts:

- [Library](library.md) owns shows, movies, file rows, status enums, file names, and library paths. The import methods are in `miramedia/shows/service.py` and `miramedia/movies/service.py`. This spec describes the import part of those files.
- [Downloads](downloads.md) owns the download clients, the torrent rows, the history rows, payload screening, the `/api/v1/torrents` routes, and the `manual_parse_token` table.
- [Background jobs](../background-jobs.md) owns the task runtime, the lanes, and scheduler leadership. This spec states what the import tasks do.
- [Metadata](metadata.md) owns the provider search that a scan calls.
- [Subtitles](subtitles.md) owns the subtitle search that runs after an import.
- [Notifications and events](notifications-and-events.md) owns delivery of notifications and server-sent events.
- [System](system.md) owns storage health and the Status page.

## Concepts

| Term | Meaning |
|---|---|
| File row | One row in `episode_file` or `movie_file`. The app creates it when a download starts. It holds the import status of one library file. |
| Import status | The result for one file row. The enum is `ImportOutcome` in `miramedia/file_status.py`. |
| Scan row | One row in `scan_result_cache`. It is one folder that a library scan found and that is not fully in the library. |
| Queue row | One row in `import_queue_item`. It is a read model for the Imports page. The source rows stay the source of truth. |
| Kind | The source of a queue row: `torrent`, `scan`, `media`, or `integrity`. |
| Tab | A filtered view of the queue: `review`, `retry`, `done`, or `all`. |
| Claim | A conditional update that gives one scan row to one import job. A claim has a random token. |
| Batch | The counter for scan imports that run at the same time. It gives the total in "Importing N of M". |
| Confidence | A match score from 0 to 1 for a suggested match. |
| Source folder | The folder that holds the downloaded or scanned files. |
| Container | A hidden folder with the extracted content of one archive. |
| Sweep | The periodic job that imports finished torrents. |
| Extra | A number that keeps two files with the same quality, codec, and variant apart. |

## Data model

All six tables are in `miramedia/imports/models.py`. The full table list is in [data model](../data-model.md).

### `scan_result_cache`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row key | Primary key |
| `directory` | text | Absolute path of the scanned folder | Not null, unique |
| `payload` | JSONB | The scan result and the import state | Not null |
| `scanned_at` | timestamp with time zone | Time of the scan that wrote the row | Not null |

The index `ix_scan_result_cache_payload_status` covers the `status` key of the payload.

The payload follows `ScanResult` in `miramedia/imports/schemas.py`:

| Payload key | Meaning |
|---|---|
| `directory`, `detected_name`, `detected_year`, `media_type_hint`, `library_name` | Folder path and parsed identity |
| `size_bytes`, `file_count`, `files` | Size, count, and list of files. Each file has a relative path, a size, and a video flag. |
| `candidates` | Matches in the library |
| `provider_candidates` | Matches from metadata providers |
| `status` | The scan row state |
| `imported_name`, `imported_media_id`, `imported_media_type` | The destination of a finished import |
| `import_error` | The text of the last failure |
| `queued_at`, `claim_token`, `worker_started_at` | Claim data. These keys exist only while the row is queued. |

States of a scan row:

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| `pending` | A scan found the folder. No import ran. | `queued`, `imported`, `failed` | The resolve route claims it. An automatic import on scan sets the result. |
| `queued` | One import job owns the row. | `imported`, `failed` | The job that holds the claim token, the enqueue error path, or the reclaim task. |
| `imported` | The import succeeded. | `pending`, `failed` | A later scan finds a changed folder or a deleted library title. The state becomes `failed` when the automatic import of that folder fails. |
| `failed` | The import failed. `import_error` holds the reason. | `queued`, `pending`, `imported` | A new claim or a later scan. |

```mermaid
stateDiagram-v2
    [*] --> pending: scan finds folder
    pending --> queued: claim
    failed --> queued: claim
    queued --> imported: job completes
    queued --> failed: job fails, enqueue fails, or reclaim
    pending --> imported: automatic import succeeds
    pending --> failed: automatic import fails
    imported --> pending: folder changed or title removed
    imported --> failed: automatic import of a changed folder fails
    failed --> pending: next scan finds folder
```

### `import_queue_item`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row key | Primary key |
| `kind` | string | `torrent`, `scan`, `media`, or `integrity` | Not null |
| `ref_id` | string | Key of the source row. For a scan row it is the folder path. | Not null |
| `tab` | string | `review`, `retry`, `done`, or `all` | Not null |
| `bucket_rank` | integer | Sort group. Review is 0, Retry is 1, Done is 2. | Not null, server default 0 |
| `sort_at` | timestamp with time zone | Time for the order inside a group | Not null |
| `payload` | JSONB | The item that the API returns | Not null |
| `search_fields` | text array | Lowercase text for the search | Not null, no default |

The unique constraint `uq_import_queue_item_ref` covers `kind`, `ref_id`, and `tab`. The index `ix_import_queue_item_tab_sort` covers `tab`, `bucket_rank`, and `sort_at`. One source row can have one queue row in each tab.

### `import_queue_bootstrap`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | string, 16 | Always `current` | Primary key. The check `import_queue_bootstrap_singleton` allows one value. |
| `built_at` | timestamp with time zone | Time of the last full rebuild | Not null |

The row states that a full rebuild committed. An empty queue is valid, so a row count cannot tell that. A migration that empties `import_queue_item` must also delete this row.

### `scan_run`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | string, 16 | Always `current` | Primary key. The check `scan_run_singleton` allows one value. |
| `state` | string, 16 | State of the library scan | Default `idle` |
| `started_at` | timestamp with time zone | Start of the last scan | Nullable |
| `finished_at` | timestamp with time zone | End of the last scan | Nullable |
| `items_found` | integer | Folders that are not imported after the scan | Default 0 |
| `last_error` | text | Text of the last failure | Nullable |

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| `idle` | No scan ran. | `running` | The scan route or the scan job |
| `running` | A scan is queued or active. | `running`, `done`, `error` | The scan job, or the scan route when the enqueue fails |
| `done` | The last scan finished. | `running` | The scan route or the scan job |
| `error` | The last scan failed. | `running` | The scan route or the scan job |

### `import_batch`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | string, 16 | Always `current` | Primary key. The check `import_batch_singleton` allows one value. |
| `total` | integer | Scan rows claimed since the batch started | Default 0 |

The batch has no state column. Its state comes from the data:

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| Idle | `total` is 0 and no scan row is `queued`. | Active | The first claim |
| Active | At least one scan row is `queued`. | Active, idle | Each claim adds 1. The completion that leaves no queued row sets `total` to 0. |

The number of finished imports is `total` minus the number of queued scan rows. The API computes it on read.

### `ignored_import_path`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row key | Primary key |
| `path` | text | Folder that scans skip | Not null, unique |
| `created_at` | timestamp with time zone | Time of the ignore action | Not null |

### Import state of a file row

The columns `import_status`, `import_error`, `imported_at`, `last_attempt_at`, `attempt_count`, and `sha1` are on `episode_file` and `movie_file`. The [library](library.md) spec owns both tables.

| Status | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| `pending` | No import result exists. | `imported`, `failed_no_match`, `failed_io`, `ambiguous` | The import run |
| `imported` | The library file exists and the row names it. | `pending`, any result | A manual retry of the torrent, or a sweep that another file row of the same torrent causes |
| `failed_no_match` | No source file matches the episode. | `pending`, any result | A sweep below five attempts, or a manual retry or map |
| `failed_io` | The files are missing, the disk is full, or the import raised an error. | `pending`, any result | A sweep or a manual retry |
| `ambiguous` | Two movie videos have a similar size. | `pending`, any result | A sweep, a manual retry, or a manual map |

Each import result adds 1 to `attempt_count` and sets `last_attempt_at`. The manual reset to `pending` changes neither column. Only the `imported` status sets `imported_at`.

## Behavior

### Finished download to sweep

The task `detect_finished_downloads_task` runs each minute. It reads the live status of the active torrents. It screens finished torrents for decoy payloads before it saves the finished status. Then it queues both import sweeps through `enqueue_import_all` in `miramedia/scheduler_tasks/dispatch.py`. A sweep also runs on its own interval.

The native client can use a separate folder for incomplete downloads. In that case the client moves the files itself. `miramedia/torrents/backends/native.py` reports the torrent as finished only after the move lands. REQ-IMP-003 gives one exception. The [downloads](downloads.md) spec describes the clients.

A sweep calls `import_all_torrents` in `miramedia/media_service.py`. It works on one media type:

1. Repair failed file rows that have no torrent but have a library file on disk.
2. Read the finished torrents.
3. Skip a torrent that is fully imported, not due, or not linked to media.
4. Import each remaining torrent in its own background session.
5. Publish the event `torrent.refresh`.

| ID | Requirement |
|---|---|
| REQ-IMP-001 | The detector must run each minute and must queue the movie sweep and the show sweep when it finds a new finished torrent that passes the payload screen. It must skip its run when an earlier run is active in the same process. |
| REQ-IMP-002 | The detector must screen the reported file list of a finished torrent before it saves the finished status. |
| REQ-IMP-003 | With a separate incomplete folder, the native client must not report a torrent as finished until its files are in the completed folder. Exception: when the client cannot make a safe path from the torrent title, it treats the files as moved. |
| REQ-IMP-004 | The native client must issue a move again when the move did not land after 60 seconds, and must log a warning. While the client still moves the files, it must not issue a new move. |
| REQ-IMP-005 | A sweep must skip its run when a sweep of the same media type is active in the same process. |
| REQ-IMP-006 | A sweep must import each torrent in a separate session, so that one failure does not stop the other torrents. |
| REQ-IMP-007 | When an import raises an error, the sweep must set each file row that is not imported to `failed_io` with the error "Import raised; see logs." |
| REQ-IMP-008 | A sweep must set a failed file row without a torrent to `imported` when its library file exists. |

### Source folder

`get_torrent_filepath` in `miramedia/torrents/paths.py` finds the source folder under the completed root. It tries the exact title, then the sanitized title, then a word match.

| ID | Requirement |
|---|---|
| REQ-IMP-009 | A torrent import must read source files only under the completed download root. A scan import reads the scanned folder in a library root. |
| REQ-IMP-010 | The word match must accept a folder only when it contains at least 60 percent of the title words. Quality and codec words, such as `1080p` and `x265`, do not count. The folder with the best score wins. |
| REQ-IMP-011 | The word match must refuse a folder when both names have season or year markers and no marker is equal. One equal marker is sufficient, so an equal year with a different season is accepted. |
| REQ-IMP-012 | The source folder search must refuse symbolic links. |

### File discovery

`get_files_for_import` in `miramedia/imports/files.py` lists the files, extracts the supported archives, and lists the files again. It returns videos and subtitles.

- Video extensions: `.mkv`, `.mp4`, `.avi`, `.mov`, `.wmv`, `.m4v`, `.flv`, `.webm`, `.mpg`, `.mpeg`, `.ts`, `.m2ts`, `.vob`, `.iso`.
- Subtitle extensions: `.srt`, `.ass`, `.ssa`, `.sub`, `.vtt`, `.idx`.

The sample filter removes files that belong to extras. It uses words such as `sample`, `trailer`, `extras`, `featurette`, and `bonus`.

| ID | Requirement |
|---|---|
| REQ-IMP-013 | Discovery must return only regular files whose resolved path is inside the source folder. |
| REQ-IMP-014 | Discovery must skip symbolic links. |
| REQ-IMP-015 | Discovery must drop the files in an inner folder whose name marks an extra. |
| REQ-IMP-016 | Discovery must drop a file whose name marks a sample when the file is not a video or is smaller than 50 MiB. REQ-IMP-018 gives the exception for a subtitle. |
| REQ-IMP-017 | Discovery must keep a video of 50 MiB or more even when its file name contains a sample word. REQ-IMP-015 still applies when an inner folder marks an extra. |
| REQ-IMP-018 | Discovery must keep a subtitle that the sample filter removed when its name starts with the stem of a kept video in the same folder. |

### Archive extraction

A release can contain archives. `miramedia/imports/archive_extraction.py` classifies each file by extension, then by media type. It extracts only formats that the standard library can read inside fixed bounds.

| Format | Extensions | Result |
|---|---|---|
| ZIP | `.zip` | Extracted |
| TAR | `.tar` | Extracted |
| TAR with gzip | `.tar.gz`, `.tgz` | Extracted |
| TAR with bzip2 | `.tar.bz2`, `.tbz2` | Extracted |
| gzip, single file | `.gz` | Extracted |
| bzip2, single file | `.bz2` | Extracted |
| RAR | `.rar`, `.cbr`, `.rev` | Rejected. It needs an external program. |
| 7z | `.7z`, `.cb7` | Rejected. It needs an external program. |
| FreeArc | `.arc` | Rejected. It needs an external program. |
| TAR with xz | `.tar.xz`, `.txz` | Rejected. No bounded parser exists in the app. |
| ZIP64 | `.zip` with ZIP64 records | Rejected. The app cannot check it safely before extraction. |

| Bound | Value |
|---|---|
| Entries in one archive | 10,000 |
| Expanded size of one archive | 50 GiB. TAR padding counts. |
| ZIP central directory | 64 MiB |
| Read chunk | 64 KiB |

| ID | Requirement |
|---|---|
| REQ-IMP-019 | The app must skip an archive with an unsupported extension or media type and log a warning. A ZIP64 file is not known before the ZIP check, so it is a failed extraction (REQ-IMP-020). The import of the other files must continue. |
| REQ-IMP-020 | A failed extraction must be logged. The import of the other files must continue. |
| REQ-IMP-021 | Extraction must stop when an archive has more than 10,000 entries. |
| REQ-IMP-022 | Extraction must stop when the expanded size is more than 50 GiB. |
| REQ-IMP-023 | The ZIP check must run before extraction. It must reject symbolic links, multiple disks, ZIP64 records, and a central directory larger than 64 MiB. An encrypted entry must fail when the extraction opens it. |
| REQ-IMP-024 | The TAR parser must accept only regular files and folders. It must reject PAX headers and GNU long-name headers. |
| REQ-IMP-025 | Extraction must reject an entry name that is empty, absolute, has a drive letter, has a `..` part, or has a backslash. |
| REQ-IMP-026 | Extraction must reject an entry name with a control character, one of `*`, `?`, `:`, a percent-encoded separator, a percent-encoded dot pair, a trailing dot, or a trailing space. |
| REQ-IMP-027 | Extraction must reject Windows reserved names. |
| REQ-IMP-028 | Extraction must reject two entries whose names are equal after Unicode NFC normalization and case folding. |

### Archive swap step

The app never extracts into the final folder. The swap has these steps:

1. Create a private staging folder `.mm-extract-<hex>` with mode 0700 in the parent of the folder that holds the archive. Open it by descriptor and refuse links.
2. Extract into the staging folder.
3. Check that the result has only regular files and folders, with no symbolic or hard links.
4. Create a private build folder `.mm-publish-<hex>` and rename the staging folder to `payload` inside it.
5. Compute a SHA-256 digest of the file tree. Write the marker `.mm-complete-<digest>`.
6. Rename the build folder to `.mm-archive-<digest>` in the folder that holds the archive. The rename is atomic and never replaces an existing folder.
7. Check the identity of the published folder. A failed check raises an error and leaves the folder in place.

A failure before step 6 ends moves the build folder to `.mm-quarantine-<hex>`.

Files get mode 0644, folders get mode 0755, and the container gets mode 0750.

| ID | Requirement |
|---|---|
| REQ-IMP-029 | Extraction must use a private staging folder that is outside the folder that holds the archive. For an archive in a subfolder, the staging folder is inside the source folder. |
| REQ-IMP-030 | Publication must use one atomic rename that does not replace an existing entry. Linux uses `renameat2` and macOS uses `renameatx_np`. |
| REQ-IMP-031 | On a platform without that rename or without descriptor-relative file calls, extraction must fail. It must not use a weaker method. |
| REQ-IMP-032 | A repeated extraction of the same content must use the existing complete container. |
| REQ-IMP-033 | Discovery must ignore a container without a valid completion marker and must log a warning. When a complete container is at the top level of the source folder, discovery does not examine the other containers there and logs no warning. |
| REQ-IMP-034 | Discovery must ignore staging, build, and quarantine folders. |
| REQ-IMP-035 | When a complete container is at the top level of the source folder, discovery must return only files from container payloads. |

### Matching shows

The media link comes from the download. The file row already names the episode. The import only finds the source video for each file row. `import_show_from_torrent` in `miramedia/shows/service.py` runs it.

`match_episode_file` parses the file name with `guessit`. It compares season and episode numbers. If `guessit` gives no match, it uses the patterns `S01E02` and `1x02`. When no number matches, a special in season 0 can match by title words.

| ID | Requirement |
|---|---|
| REQ-IMP-036 | The import must give each file row the first video whose season and episode match. |
| REQ-IMP-037 | One source video with several episodes must be able to serve several file rows. |
| REQ-IMP-038 | A season 0 file that has no number match must match by title when it has at least 60 percent of the words of the special title, without the show words. When no title words remain, the file must match only as the only video. A folder import then also needs season 0 to have only one episode. |
| REQ-IMP-039 | A file row without a matching video must become `failed_no_match` with the error "No matching video file". The app must send a notification. |
| REQ-IMP-040 | When the source folder has no video, each file row must become `failed_io` with the error "Source files missing on disk." |

### Matching movies

`import_movie_from_torrent` in `miramedia/movies/service.py` picks the largest video.

| ID | Requirement |
|---|---|
| REQ-IMP-041 | The import must ignore movie videos smaller than 100 MiB, unless all videos are smaller than 100 MiB. |
| REQ-IMP-042 | A torrent import must use only the largest video. |
| REQ-IMP-043 | When the second video has at least 80 percent of the size of the largest video, all file rows of the torrent must become `ambiguous`. |
| REQ-IMP-044 | An ambiguous movie must cause the notification "Manual Import Required". |

### Title checks

The torrent import has no title gate. It trusts the media link that the download step created. It does not compare the show or movie title with the source file name. Three other rules protect the title:

- The indexer search checks titles before a download. See [indexers](indexers.md).
- The source folder search refuses a folder that shares no season or year marker with the torrent title. See REQ-IMP-011.
- The library scan scores the folder name and keeps weak matches for review. See REQ-IMP-083.

### File analysis

`miramedia/torrents/mediainfo.py` runs `ffprobe` on the source video. When `ffprobe` is missing, fails, or gives no height, the app parses the file name with `guessit`.

| Field | Source |
|---|---|
| Quality | Video height. At least 2000 lines is UHD, at least 1000 is full HD, at least 700 is HD, and more than 0 is SD. The fallback is the file name. |
| Codec | `ffprobe`, then the file name |
| HDR | `ffprobe` only |
| Release source | File name only |

| ID | Requirement |
|---|---|
| REQ-IMP-045 | One `ffprobe` call must stop after 60 seconds. |
| REQ-IMP-046 | The app must limit parallel `ffprobe` calls for imports and encodes to `MIRAMEDIA_MEDIAINFO_CONCURRENCY` in each process. The default is 2, and a value below 1 becomes 1. The `embeddedsubtitles` plugin runs `ffprobe` without this limit. |
| REQ-IMP-047 | An import must continue with file name data when `ffprobe` gives no usable result. |
| REQ-IMP-048 | The import must not use the quality that the indexer claimed. |

### Naming and duplicates

The library name comes from the templates in the [library](library.md) spec. The parts are codec, HDR, source, variant, and extra.

| ID | Requirement |
|---|---|
| REQ-IMP-049 | Two files of one movie or one episode with the same quality, codec, and variant must get different `extra` values. The first is empty, the next are `2`, `3`, and so on. |
| REQ-IMP-050 | The target name must be the full stem plus the source suffix. A dot in a title must not cut the name. |
| REQ-IMP-051 | A scan import or a manual map must detect a renamed copy of a file that is already in the same slot. The same inode or the same size identifies the copy. |
| REQ-IMP-052 | For a renamed copy whose source file is not already in the target folder, the app must rename the existing file and its sidecar files and update the row. It must not create a second file. |

### Link step

`import_file` in `miramedia/imports/files.py` puts one file into the library. It tries a hard link first. A hard link needs no extra space, but the space check for a video runs before the link. If the link fails, for example across two file systems, it copies the file.

Both ways write a temporary file `<name>.<12 hex>.mmpart` in the target folder. One atomic replace then gives it the final name.

The import never moves a torrent source file. The torrent can continue to seed until cleanup. A source file that is already in the target folder is renamed in place.

| ID | Requirement |
|---|---|
| REQ-IMP-053 | The app must try a hard link before a copy. |
| REQ-IMP-054 | The app must check the free space before it links or copies a video, and before it copies a subtitle. A rename in the same folder has no check. When the app cannot read the free space, it logs a warning and continues. |
| REQ-IMP-055 | A new file must appear under its final name only through an atomic replace. |
| REQ-IMP-056 | The link step must do nothing when the target is the same inode or has the same size as the source. |
| REQ-IMP-057 | Before it writes a file, the app must delete the `.mmpart` files of the same target name that are older than 24 hours. It leaves the `.mmpart` files of other names. |
| REQ-IMP-058 | In a torrent import, a disk space error or a name conflict for a video must set the file row to `failed_io`. A scan import or a manual map reports the failure and creates no file row. |

### Subtitles and follow-up

| ID | Requirement |
|---|---|
| REQ-IMP-059 | An episode subtitle must match by season and episode. A movie subtitle must have a detected language. |
| REQ-IMP-060 | A subtitle must use the video stem plus the language, then `forced` or `sdh` when it applies, then a number when another subtitle of the same import already uses the name. An episode subtitle without a detected language has no language part. |
| REQ-IMP-061 | A disk space error on a subtitle must not fail the video import. |
| REQ-IMP-062 | After a successful video import, the app must refresh the media state and clear the disk scan cache. |
| REQ-IMP-063 | After a scan import, the subtitle search must cover only episodes that have a file row. A scan import must not start an automatic download. |

After an import the app also starts the native subtitle search when it is on, and tells Bazarr when it is configured. See [subtitles](subtitles.md).

### Record of the result

The import writes the result to the file row and to the `torrent_history` table. The history row stays after the torrent row is gone, so the Done tab keeps the entry.

| ID | Requirement |
|---|---|
| REQ-IMP-064 | After an import, the app must try to write the history row before it removes the torrent. A failed write is logged and does not stop the cleanup. |
| REQ-IMP-065 | When an import run ends with all file rows of the torrent `imported` and `[misc] cleanup_after_import` is true, the app must remove the torrent and its files from the client and delete the torrent row. A failed cleanup is logged. A manual map does no cleanup. |
| REQ-IMP-066 | Cleanup must not delete a library file. |
| REQ-IMP-067 | When an import run ends and a file row is not `imported`, the app must keep the torrent and must send a failure notification. An import that raises an error sends no failure notification. A sweep only logs that error and sets the file rows. |
| REQ-IMP-068 | At the end of an import run, the app must schedule an update of the torrent queue row and of its history queue row. |

### Automatic retry

`is_due_for_retry` in `miramedia/torrents/service.py` decides if a sweep imports a torrent again. `can_auto_retry_import` in `miramedia/file_status.py` selects the file rows that count.

The delay in minutes is 2 to the power of (attempts minus 1), with a maximum of 120. The attempts value is the highest value among the file rows that can retry. The delay starts at the latest attempt.

| Attempts | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 or more |
|---|---|---|---|---|---|---|---|---|
| Delay in minutes | 1 | 2 | 4 | 8 | 16 | 32 | 64 | 120 |

The sweep interval limits the precision. With the default interval of 5 minutes, a delay of 1 minute ends at the next sweep.

| ID | Requirement |
|---|---|
| REQ-IMP-069 | An `imported` file row must not cause a retry. |
| REQ-IMP-070 | A `failed_no_match` file row with 5 or more attempts must not cause an automatic retry. It must wait for a manual match or a manual retry. The row still gets a new attempt when another file row of the same torrent causes an import, because the import processes all rows. |
| REQ-IMP-071 | `failed_io`, `ambiguous`, and `pending` file rows must stay eligible for automatic retry. The number of attempts has no limit. |
| REQ-IMP-072 | A torrent with an eligible file row that has no attempt must be due immediately. |
| REQ-IMP-073 | The retry delay must double after each attempt and must not exceed 120 minutes. |
| REQ-IMP-074 | A torrent without an eligible file row must not be due. |
| REQ-IMP-075 | A manual retry must ignore the delay and the attempt limit. |

### Library scan

A scan finds folders in the library roots that the database does not know. A user starts it, or a schedule starts it. Both use `_scan_and_cache` in `miramedia/imports/tasks.py`.

The roots are `[misc] show_directory`, `[misc] movie_directory`, and the folders in `[misc] show_libraries` and `[misc] movie_libraries`.

The scan has these phases. It opens a short database session for each phase.

1. Set `scan_run` to `running`.
2. Walk the roots, score the library matches, and search the providers.
3. Read a snapshot of the scan rows and the tracked titles.
4. Import strong matches when automatic import is on.
5. Publish the scan rows and set `scan_run` to `done`.

An error in phases 2 to 5 sets `scan_run` to `error` with the error text.

| ID | Requirement |
|---|---|
| REQ-IMP-076 | A scan must skip hidden entries, folders that contain a `.mmignore` file, ignored paths, symbolic links to folders, and real paths that it already visited. |
| REQ-IMP-077 | The scan must assign a video to its nearest parent folder that is not a season or specials folder. |
| REQ-IMP-078 | The scan must not report a library root as a media folder. |
| REQ-IMP-079 | The scan must not list a folder when its provider ID tag matches a library title and the name of each video starts with the name of an imported library file of that title. The scan compares names, not content, so it lists a copy with another name. A folder name without the tag does not identify a known title. |
| REQ-IMP-080 | Only one scan must run at a time in one process. |
| REQ-IMP-081 | A manual scan request must return "scan already in progress" when `scan_run` is `running`. |
| REQ-IMP-082 | When the scan job cannot be queued, `scan_run` must become `error` with the reason. |

### Suggested matches

| ID | Requirement |
|---|---|
| REQ-IMP-083 | A provider ID tag in the folder name that matches a library title must give confidence 1.0. |
| REQ-IMP-084 | Other library matches must use the shared words divided by all words of the two titles. An equal year adds 0.2. A different year subtracts 0.4. The result stays between 0 and 1. |
| REQ-IMP-085 | The scan must drop a library match with a score of 0.3 or less and must keep at most 5 scored library matches. A match by provider ID tag comes first and does not count in the 5. |
| REQ-IMP-086 | The provider search must run only when `[imports] provider_search_on_scan` is true and the best library match is below `[misc] auto_pick_confidence_threshold`. |
| REQ-IMP-087 | The scan must drop a provider result with a score of 0.3 or less, must merge equal provider results, and must keep at most `[imports] provider_search_max_results`. |
| REQ-IMP-088 | A provider failure must be logged and must not stop the scan. |
| REQ-IMP-089 | Automatic import must run only when `[imports] auto_import_on_scan` is true and the best confidence is at least `[imports] auto_import_min_confidence`. |
| REQ-IMP-090 | When a library match and a provider match have equal confidence, automatic import must use the library match. |

### Publication of scan rows

A user can start an import while a scan runs. The scan therefore must not overwrite a row that changed after its snapshot.

| ID | Requirement |
|---|---|
| REQ-IMP-091 | A scan must update or delete a scan row only when the row equals the snapshot and is not `queued`. |
| REQ-IMP-092 | A scan must insert a row only when no row for the folder exists and the path is not ignored. |
| REQ-IMP-093 | A scan must lock rows in folder order and must write in chunks of 500 rows. |
| REQ-IMP-094 | An `imported` scan row must stay resolved while its title is in the library and its file count and size are unchanged. |
| REQ-IMP-095 | A scan must keep `imported` and `failed` rows of folders that it did not find again. |
| REQ-IMP-096 | After publication, the scan must schedule a queue rebuild. |

### Manual import of a scanned folder

The user picks a destination on the Imports page. The destination is a library title or a provider result. The route `/api/v1/imports/resolve` claims the scan row and queues `resolve_import_task`. The job creates the title when needed, imports the files, and writes the result.

`import_show_from_directory` and `import_movie_from_directory` do the file work. If the source folder is not the canonical library folder, the app first renames it to `.<name>`. A later scan then does not see it. The source folder stays on disk.

| ID | Requirement |
|---|---|
| REQ-IMP-097 | A scan request must name exactly one destination: `media_id`, or `external_id` with `metadata_provider`. |
| REQ-IMP-098 | The path must resolve inside a library root of the requested media type. The route and the job must both check this. |
| REQ-IMP-099 | A claim must succeed only from `pending` or `failed` with an equal media type. One conditional update must do the check and the change. |
| REQ-IMP-100 | A claim must add 1 to `import_batch.total` in the same transaction. |
| REQ-IMP-101 | When the enqueue fails, the row must become `failed`, the total must go down by 1, and the route must return 503. |
| REQ-IMP-102 | A job must change files only when its claim token matches and no other job started for that claim. |
| REQ-IMP-103 | While a row is `queued`, only the job that holds the claim must write `imported`. That job, the enqueue error path, and the reclaim can write `failed`. |
| REQ-IMP-104 | When the end of a job, a failed enqueue, or a reclaim leaves no `queued` scan row, `import_batch.total` must become 0. An ignore action and a clear of the scan cache do not reset the total. |
| REQ-IMP-105 | A show import from a folder must skip seasons and episodes that the user marked as skipped. |
| REQ-IMP-106 | A folder import must skip a video whose inode is already linked to the same episode or movie. A folder where all matched videos are already linked must count as success. |
| REQ-IMP-107 | A movie import from a folder must import each selected video as its own file row. A video that is already in the library gets no new row (REQ-IMP-052 and REQ-IMP-106). |

### Recovery of interrupted scan imports

A queued row can lose its job. `reclaim_stale_queued_imports_task` returns such rows to `failed`, so that the user can start again. The new start works only while the source folder has its stored name. See the rename defect in the known gaps. It runs every 10 minutes. The same logic runs once at startup.

| ID | Requirement |
|---|---|
| REQ-IMP-108 | A queued row whose job did not start for 30 minutes must become `failed`. |
| REQ-IMP-109 | A queued row whose job started more than 6 hours ago must become `failed`. |
| REQ-IMP-110 | A queued row with a missing or invalid time must get a new time and must wait one full period. |
| REQ-IMP-111 | A reclaim must change a row only when its token and time are unchanged since the read. |
| REQ-IMP-112 | A reclaim must update rows in batches of at most 500. |

### Recovery actions

The user recovers a torrent item in three ways: map, retry, or remove. The map dialog uses `/api/v1/torrents/{torrent_id}/files` and `/api/v1/torrents/{torrent_id}/map`, which the [downloads](downloads.md) spec owns.

| ID | Requirement |
|---|---|
| REQ-IMP-113 | A torrent retry must set the linked file rows to `pending`, clear the error, and run the import. The resolve route runs the retry in the background. The routes `/api/v1/torrents/{torrent_id}/retry-import` and `/api/v1/torrents/bulk-retry-import` run it in the request. |
| REQ-IMP-114 | The `map` action of the resolve route must not change a torrent or its file rows. The route returns 202 with `ok` true. For a torrent with linked media, the job then logs that the caller must use the map route. A scan item ignores the action and starts an import. |
| REQ-IMP-115 | A manual map must refuse a source path outside the torrent folder. An error on one file must not stop the other files. |
| REQ-IMP-116 | An ignore action on a torrent must stop the download, delete the torrent row, and remove its queue rows in the same request. A `RuntimeError` from the client step or a failed row delete does not stop the action. Another client error fails the request before the row delete. For an unknown torrent, the action removes only the queue rows. |
| REQ-IMP-117 | An ignore action on a torrent must delete the downloaded files only when `delete_files` is true. |
| REQ-IMP-118 | An ignore action on a scanned folder must store the path and delete the scan row. Later scans must skip the path. |
| REQ-IMP-119 | A stop-ignoring action must remove the path from the list. The folder must appear again only after the next scan. It must not start a scan or an import. |

An integrity item has two actions. **Accept current** clears the error and the stored checksum. **Dismiss** clears only the error. Both routes are under `/api/v1/torrents/integrity/`.

### Unified queue

The Imports page reads one table, `import_queue_item`. `miramedia/imports/queue/` fills it from four sources:

| Kind | Source |
|---|---|
| `torrent` | Finished torrents |
| `scan` | Scan rows |
| `media` | Imported rows of `torrent_history` |
| `integrity` | File rows with a checksum mismatch |

An item is in these tabs:

| Kind | `review` | `retry` | `done` | `all` |
|---|---|---|---|---|
| `torrent` | A file row is `ambiguous` or `failed_no_match`. | A file row is `failed_io`, or is not imported after 5 or more attempts. | Never | Always |
| `scan` | The state is not `imported`. | Never | The state is `imported`. | Always |
| `media` | Never | Never | Always | Always |
| `integrity` | Always | Never | Never | Always |

A torrent can be in `review` and `retry` at the same time.

| ID | Requirement |
|---|---|
| REQ-IMP-120 | A torrent whose files are all imported must not have a queue row. Its history row represents it. |
| REQ-IMP-121 | The order must be `bucket_rank` ascending, `sort_at` descending, `kind` ascending, then `ref_id` ascending. |
| REQ-IMP-122 | One SQL statement must return the page, the total, and the bootstrap state. |
| REQ-IMP-123 | The first request without a bootstrap row must build the queue in that request. |
| REQ-IMP-124 | A search must accept at most 200 characters. It must trim the text, change it to lowercase, and match it as a plain substring. |
| REQ-IMP-125 | A blank search must return the whole tab. |
| REQ-IMP-126 | A search must match each field alone. It must not match text across two fields. |

Search fields:

| Kind | Fields |
|---|---|
| `torrent` | Torrent title, media name |
| `media` | Media name, torrent title |
| `integrity` | Media title, file path |
| `scan` | Detected name, folder path |

### Queue publication order

A full rebuild runs in this order:

1. Release the database session of the caller.
2. Take the lock of the process.
3. Collect the items from the four sources. This step can read files and call the download client.
4. Take the Postgres advisory lock `4871260043` for the transaction.
5. Delete all queue rows and insert the new rows.
6. Write the bootstrap row.
7. Commit.
8. Publish the event `torrent.refresh`.

A change of one item updates only the rows of that item. It takes the same advisory lock. REQ-IMP-129 gives one exception.

| ID | Requirement |
|---|---|
| REQ-IMP-127 | A rebuild must replace all rows and write the bootstrap row in one transaction. |
| REQ-IMP-128 | A rebuild must publish `torrent.refresh` only after the commit. |
| REQ-IMP-129 | Full rebuilds and single-item updates must take the same advisory lock, so that two processes do not write the queue at the same time. Exception: the ignore action on a torrent deletes its queue rows without the lock. |
| REQ-IMP-130 | Scheduled rebuilds and scheduled updates must wait 2 seconds and must merge the requests of that time. A new request during the wait starts the 2 seconds again. |
| REQ-IMP-131 | A rebuild request during an active rebuild must cause one more rebuild. |
| REQ-IMP-132 | The app must rebuild the queue about 10 seconds after startup. A failure there must not stop the app. |

### Locks

| Lock | Scope | Protects |
|---|---|---|
| `scheduler_task_lock` in `miramedia/scheduler_tasks/locks.py` | One process | Overlap of the same scheduled job. A job that finds the lock held skips its run. |
| `_SCAN_LOCK` in `miramedia/imports/tasks.py` | One process | Overlap of two library scans |
| `_rebuild_lock` in `miramedia/imports/queue/sync.py` | One process | Overlap of two queue rebuilds |
| Advisory lock `4871260043` | All processes on one database | Writes to the queue table, except the delete in the ignore action |
| Claim token in `scan_result_cache` | All processes on one database | One import job for each scan claim |

The scheduler locks are `asyncio` locks. They do not work across processes. Scheduler leadership gives that protection, because only the leader runs jobs. See [background jobs](../background-jobs.md).

### Integrity audit

The audit is off by default. `verify_imported_files_task` hashes the imported library files. The first pass stores a SHA1 for each file. A later pass compares the file with the stored value.

| ID | Requirement |
|---|---|
| REQ-IMP-133 | The audit must do nothing when `[misc] integrity_check_enabled` is false. |
| REQ-IMP-134 | The audit must read file rows in chunks of 100 and must not hold a database session while it hashes. |
| REQ-IMP-135 | The audit must hash at most `MIRAMEDIA_SHA1_CONCURRENCY` files at the same time, default 4. |
| REQ-IMP-136 | A different hash must write an error that starts with "sha1 mismatch" to the file row. The import status must stay `imported`. |
| REQ-IMP-137 | The audit must write only when the stored hash and error are unchanged since the read. |
| REQ-IMP-138 | The audit must fix its row range at the start, so that new imports do not extend the run. |
| REQ-IMP-139 | The audit must skip a missing file. |
| REQ-IMP-140 | An audit that finds a mismatch must schedule a queue rebuild. |

### Disk scan cache

The show service checks if episode files exist on disk. The cache in `miramedia/disk_scan_cache.py` prevents a new folder read for each request. The movie service only clears it. The cache lives in memory in one process and holds at most 8,192 entries.

| ID | Requirement |
|---|---|
| REQ-IMP-141 | A cache entry must expire after `MIRAMEDIA_DISK_SCAN_CACHE_TTL` seconds, default 30. |
| REQ-IMP-142 | A value of 0 must turn off the use of the cache in the show service. |
| REQ-IMP-143 | An import or a file delete must clear the full cache of the process. Exception: the delete paths of shows, movies, and files do not clear it, so a deleted file can appear as present until its entry expires. |
| REQ-IMP-144 | A clear of the cache must hold the same thread lock as the cache reads and writes. |

### Library watcher

The watcher in `miramedia/library_watcher.py` is an optional loop. It does not watch file events and it does not start a library scan. In each cycle it refreshes the stored media state of all titles and clears the disk scan cache.

| ID | Requirement |
|---|---|
| REQ-IMP-145 | The watcher must start only when `MIRAMEDIA_LIBRARY_WATCHER` is `true`. |
| REQ-IMP-146 | The watcher must wait `MIRAMEDIA_LIBRARY_WATCHER_INTERVAL` seconds between cycles, default 120 and at least 30. |
| REQ-IMP-147 | The watcher must stop at the start when no folder is set in `[misc] show_libraries` or `[misc] movie_libraries`. |
| REQ-IMP-148 | An error in one cycle must be logged. The loop must continue. |

## API

All routes are in `miramedia/imports/router.py`. "User" is any active user. "Superuser" is an administrator.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/imports` | User | One page of a tab |
| GET | `/api/v1/imports/counts` | User | Counts for the tabs and the import progress |
| POST | `/api/v1/imports/resolve` | Superuser | Queue an import or a retry. Returns 202. |
| POST | `/api/v1/imports/ignore` | Superuser | Remove a torrent or ignore a folder |
| GET | `/api/v1/imports/ignored` | Superuser | List ignored paths, newest first |
| DELETE | `/api/v1/imports/ignored/{ignored_id}` | Superuser. An API token needs the scope `downloads:write`. | Stop ignoring a path. Returns 204, also for an unknown ID. |
| POST | `/api/v1/imports/scan` | Superuser | Start a library scan. Returns 202. |
| GET | `/api/v1/imports/scan/status` | User | State of the last scan |
| DELETE | `/api/v1/imports/scan/cache` | Superuser | Delete all scan rows |

API tokens work only on the stop-ignoring route. The other eight routes answer 403 to a token, because they have no token scope.

Query parameters of `/api/v1/imports`:

| Parameter | Default | Limits |
|---|---|---|
| `tab` | `review` | `review`, `retry`, `done`, `all` |
| `offset` | 0 | At least 0 |
| `limit` | 50 | 1 to 200 |
| `q` | None | At most 200 characters |

`/api/v1/imports/counts` returns `review`, `retry`, `done`, `all`, `importing`, and `import_total`. `importing` is the number of queued scan rows. `import_total` is the size of the batch.

Body of `/api/v1/imports/resolve`:

| Field | Use |
|---|---|
| `kind` | `torrent` or `scan` |
| `id` | Torrent ID, or the folder path of the scan row |
| `action` | Torrent only. `retry` is the default. `map` is the other value. |
| `media_type` | Scan only. Required. |
| `media_id` | Scan only. An existing title. |
| `external_id`, `metadata_provider` | Scan only. A provider result. The job creates the title. |

Error answers of the scan branch:

| Code | Cause |
|---|---|
| 400 | The media type is missing, or the destination is not exactly one of the two forms. |
| 404 | The path is outside the library roots, or no scan row exists. |
| 409 | The row is not `pending` or `failed`, or the media type is different. |
| 503 | The job could not be queued. |

The torrent branch only queues the job. A wrong ID fails in the job, and the route still returns 202.

The body of `/api/v1/imports/ignore` has `kind`, `id`, and `delete_files`. The default of `delete_files` is false. It applies only to a torrent.

These routes belong to [downloads](downloads.md) and support this domain: `/api/v1/torrents/{torrent_id}/files`, `/api/v1/torrents/{torrent_id}/map`, `/api/v1/torrents/{torrent_id}/retry-import`, `/api/v1/torrents/bulk-retry-import`, `/api/v1/torrents/integrity/mismatches`, `/api/v1/torrents/integrity/{media_type}/{file_id}/rebaseline`, and `/api/v1/torrents/integrity/{media_type}/{file_id}/dismiss`.

## Background tasks

The schedules are in `miramedia/scheduler.py`. The task bodies are in `miramedia/scheduler_tasks/media.py`, `miramedia/scheduler_tasks/maintenance.py`, `miramedia/scheduler_tasks/integrity.py`, and `miramedia/imports/tasks.py`.

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `import_all_movie_torrents_task` | background | `*/N * * * *`, where N is `[misc] import_sweep_interval_minutes`. The detector also queues it. | Import finished movie torrents | Imported torrents are skipped. The link step does nothing for an equal target. |
| `import_all_show_torrents_task` | background | Same as the movie sweep | Import finished show torrents | Same as the movie sweep |
| `detect_finished_downloads_task` | background | `* * * * *` | Find finished downloads and queue the sweeps | It compares the stored status with the live status. |
| `reclaim_stale_queued_imports_task` | background | `*/10 * * * *` | Return lost scan imports to `failed` | Each change checks the token and the time. |
| `scheduled_library_scan_task` | background | `0 */N * * *`, where N is `[imports] auto_scan_interval_hours` | Run a library scan when `[imports] auto_scan_enabled` is true | Publication compares each row with the snapshot. Linked files are skipped. |
| `verify_imported_files_task` | background | `0 */N * * *`, where N is `[misc] integrity_check_interval_hours` | Audit file hashes | Each write checks the stored hash. |
| `cleanup_expired_manual_parse_tokens_task` | background | `*/15 * * * *` | Delete manual-add tokens older than 30 minutes. Owned by [downloads](downloads.md). | It deletes by age. |
| `run_library_scan_task` | interactive | On demand | Run a library scan that a user started | Same as the scheduled scan |
| `resolve_import_task` | interactive | On demand | Import one scanned folder or retry one torrent | A scan claim accepts one start. A torrent retry uses the same link step as a sweep. |

When the sweep interval is 60 minutes or more, the schedule is `0 */H * * *`, where H is the interval divided by 60 and rounded down. When an hour value is 0 or less, the app uses 1.

## Configuration

The full list of keys is in [configuration](../configuration.md).

| Key | Default | Effect |
|---|---|---|
| `[imports] provider_search_on_scan` | `true` | Search metadata providers for a folder without a strong library match |
| `[imports] provider_search_max_results` | `5` | Maximum provider results for one folder |
| `[imports] auto_import_on_scan` | `false` | Import strong matches without review |
| `[imports] auto_import_min_confidence` | `0.9` | Minimum confidence for automatic import |
| `[imports] auto_scan_enabled` | `false` | Turn on the scheduled scan |
| `[imports] auto_scan_interval_hours` | `6` | Hours between scheduled scans |
| `[misc] import_sweep_interval_minutes` | `5` | Minutes between import sweeps, at least 1 |
| `[misc] cleanup_after_import` | `true` | Remove the torrent and its downloaded data after a full import |
| `[misc] integrity_check_enabled` | `false` | Turn on the integrity audit |
| `[misc] integrity_check_interval_hours` | `168` | Hours between audits. See the known gap for values above 23. |
| `[misc] auto_pick_confidence_threshold` | `0.8` | A library match at or above this value stops the provider search |
| `[misc] show_directory`, `[misc] movie_directory` | `/data/shows`, `/data/movies` in `config.example.toml` | Default library roots |
| `[misc] show_libraries`, `[misc] movie_libraries` | Empty lists | Extra library roots |
| `[misc] torrent_directory` | `/data/torrents` in `config.example.toml` | Download root |
| `[misc] completed_torrent_path` | Empty | Folder of finished downloads. Empty means the download root. |
| `[misc] incomplete_torrent_path` | `/data/torrents/incomplete` in `config.example.toml` | Folder of active native downloads. Empty means no split. |

| Environment variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_MEDIAINFO_CONCURRENCY` | 2 | Parallel `ffprobe` calls |
| `MIRAMEDIA_SHA1_CONCURRENCY` | 4 | Parallel hash jobs in the audit |
| `MIRAMEDIA_DISK_SCAN_CONCURRENCY` | 8 | Planned limit for parallel folder reads. The app reads the value, but no code applies it. |
| `MIRAMEDIA_DISK_SCAN_CACHE_TTL` | 30 | Seconds that a folder read stays in memory |
| `MIRAMEDIA_LIBRARY_WATCHER` | `false` | Turn on the library watcher |
| `MIRAMEDIA_LIBRARY_WATCHER_INTERVAL` | 120 | Seconds between watcher cycles, at least 30 |

## User interface

The Imports page is `/dashboard/imports`. The sidebar shows it only to superusers. The page is `web/src/app/(dashboard)/dashboard/imports/page.tsx`. The list parts are in `web/src/components/imports/`. The shared parts of the web app are in [frontend](../frontend.md).

- The page shows 50 rows. The server does the paging, and the URL holds the page state.
- The status facet selects the tab. The type facet has Downloads, Scans, Imported, and Integrity. It filters only the current page. It is off during a search.
- The list can group by status or by type. A row expands to show its files.
- An error and an empty list have different messages.

| Row | Actions |
|---|---|
| Torrent | Map, retry, delete. Delete removes the torrent and its files after a confirmation. |
| Scan | Import, choose destination, ignore. A queued row shows "Importing". |
| Integrity | Accept current, dismiss. Each needs a confirmation. |
| Imported | None |

**Bulk import** takes the selected scan rows that have a destination. **Bulk retry** takes the selected torrent rows after a confirmation. Both send one request for each row and report partial failures.

The page updates in these ways:

- `web/src/hooks/use-imports-queue-observation.ts` listens to `import.updated`, `torrent.updated`, and `torrent.refresh`. The first two events share one refresh in 250 ms. `torrent.refresh` updates the lists immediately.
- The page reads the scan state every 10 seconds while a scan runs.
- The page reads the counts every 5 seconds while imports run. A message shows the finished and total numbers.
- A row changes to queued before the server confirms it. The page undoes this when the request fails.

Other places:

- The dashboard shows a banner with the failed and ambiguous counts and a link to the Imports page. The code is `web/src/app/(dashboard)/dashboard/dashboard-home.tsx`.
- The Status page lists ignored folders with **Stop ignoring**. The code is `web/src/app/(dashboard)/dashboard/system/status/ignored-imports-panel.tsx`.
- The settings tab `web/src/app/(dashboard)/dashboard/system/settings/tabs/imports-tab.tsx` edits the scan keys. Its **Clear scan cache** button calls `/api/v1/imports/scan/cache`.

User documentation:

- `web/content/docs/user-guide/importing-media.mdx`
- `web/content/docs/features/downloads-and-imports.mdx`
- `web/content/docs/configuration/imports.mdx`
- `web/content/docs/configuration/paths-and-naming.mdx`

## Failure handling and invariants

- The source rows are the source of truth. A rebuild can create the queue table again at any time.
- A torrent stays in the client until all its files are imported. A failed import therefore keeps its source.
- A partial copy never has a library name, because each write uses a temporary name first.
- The app releases the database session before it walks folders, calls `ffprobe`, copies files, or calls a provider.
- An interrupted job runs again from the start, up to 3 recovery attempts. A repeated file link does nothing.
- An interrupted manual scan import is an exception. The row already has a start time, so the second run stops as a duplicate. The reclaim task returns the row to `failed` after 6 hours.
- A lost event does not lose data. The user can refresh the page, and the next rebuild corrects the queue table.

| Failure | Result | Recovery |
|---|---|---|
| No matching file | `failed_no_match` | Five attempts, then a manual map or retry |
| Files missing | `failed_io` | Automatic retry without an attempt limit |
| Disk full | `failed_io` | Automatic retry after the user frees space |
| Two similar movie videos | `ambiguous` | Manual map. Automatic retries continue and give the same result while the files are unchanged. |
| Unsupported archive | Warning in the log. The video can be missing. | The user extracts the archive outside the app and retries. |
| Job queue not available | Scan row `failed`, answer 503 | The user selects Import again. |
| Provider not available during a scan | No provider matches | The next scan searches again. |

## Security

The shared rules are in [security](../security.md).

- A download is untrusted input. The archive rules, the bounds, and the staging folder treat each archive as hostile.
- Discovery refuses links and paths outside the source folder. This stops a release from importing a file of the host.
- A scan import accepts a path from the client. The server resolves the path and compares it with the library roots of the media type. The job repeats the check, because the path can change after the request.
- The claim token comes from the server. The public API never accepts it.
- All changes need a superuser. The list, the counts, and the scan state need an active user.
- Integrity rows are visible only to superusers. The filter is in the SQL query, so the totals do not show them to other users.
- The media probe in `miramedia/torrents/mediainfo.py` gives the path to `ffprobe` with the `file:` prefix.

## Tests

| Topic | Files |
|---|---|
| Archive parsing, bounds, and staging | `tests/test_archive_extraction.py`, `tests/test_archive_adversarial.py`, `tests/test_archive_staging_io.py`, `tests/test_archive_audit_fixes.py` |
| Archive publication and discovery | `tests/test_archive_atomic_publish.py`, `tests/test_archive_import_discovery.py`, `tests/test_archive_parent_containment.py` |
| Import runs | `tests/test_import_orchestration.py`, `tests/test_movie_import_orchestration.py`, `tests/test_import_all_preload.py`, `tests/test_import_order_independence.py`, `tests/test_import_ready_gate.py` |
| File rules | `tests/test_import_file_mechanics.py`, `tests/test_import_sample_filter.py`, `tests/test_import_status_source_dirs.py`, `tests/test_season_skip_scan_hoist.py` |
| Retry | `tests/test_import_backoff.py` |
| Scan and matching | `tests/test_import_scan.py`, `tests/test_import_candidate_matching.py`, `tests/test_import_scan_reconciliation.py`, `tests/test_import_followup.py`, `tests/test_scan_overlap_guard.py` |
| Claims and recovery | `tests/test_scan_claim.py`, `tests/test_scan_reclaim_lease.py`, `tests/integration/test_scan_claim.py`, `tests/integration/test_scan_reclaim.py` |
| Scan paths | `tests/test_scan_resolve_security.py`, `tests/test_scan_symlink_canonical_import.py` |
| Queue | `tests/test_import_queue_advisory_lock.py`, `tests/test_import_queue_bucket_rank.py`, `tests/test_import_queue_incremental.py`, `tests/test_import_queue_rebuild_guard.py`, `tests/test_import_queue_refresh_session.py`, `tests/test_import_queue_search.py` |
| Queue on Postgres | `tests/integration/test_import_queue_bootstrap.py`, `tests/integration/test_import_queue_search_parity.py` |
| Ignore actions | `tests/test_imports_ignore.py`, `tests/test_imports_ignore_torrent.py`, `tests/test_imports_ignored_api.py` |
| Integrity | `tests/test_integrity_audit_task.py`, `tests/test_integrity_compare_and_set.py`, `tests/test_integrity_mismatch_api.py`, `tests/integration/test_integrity_cas.py` |
| Disk cache and watcher | `tests/test_disk_scan_helpers.py`, `tests/test_library_watcher.py` |
| Web | `web/src/hooks/use-imports-queue.test.ts`, `web/src/hooks/use-imports-queue.test.tsx`, `web/src/hooks/use-imports-search.test.tsx`, `web/e2e/imports-recovery.spec.ts` |

The topic of each file comes from its name and test names. This spec does not claim that every requirement has a test. I found no test name for these cases: the actual run times of hour schedules above 23, a release with a video next to an archive of subtitles, and a restart during a manual scan import.

## Known gaps

### Limits

- RAR, 7z, FreeArc, TAR.XZ, and ZIP64 archives are not extracted.
- Hard links work only in one file system. Other imports are copies.
- An import starts by polling. A download client cannot notify the app.
- The scan lock and the scheduler locks work only in one process.
- A torrent import has no check of the show or movie title. A wrong link at download time gives a wrong import when the episode numbers match.
- The library watcher does not react to file events.

### Docs and code differ

- `web/content/docs/configuration/imports.mdx` and `config.example.toml` say that Import is a secondary action below `[misc] auto_pick_confidence_threshold`. `web/src/components/imports/import-row-actions.tsx` does not use the value. In the backend it controls the provider search.
- `config.example.toml` says that every imported file gets a stored SHA1. The import code stores none. The first audit pass stores it.
- The docs say that a movie folder with several primary videos is ambiguous. The size check exists only for torrent imports. A scan import takes each selected video.
- The docs say that absolute anime numbers match. `match_episode_file` compares only season and episode.
- The docs name two types in the type filter. The page has four.
- The docs do not say that a scan import renames the source folder to a hidden name.
- The model text in `miramedia/imports/models.py` names two kinds. The code uses four.

### Defects

- `miramedia/scheduler.py`: an hour interval above 23 does not work. `0 */168 * * *` runs each day at midnight, so the default weekly audit runs daily when it is on. The same applies to `[imports] auto_scan_interval_hours`.
- `miramedia/imports/service.py`: a crash can leave `scan_run` at `running`. The Scan button then refuses to start. No startup code resets the state. A rerun of the job or a scheduled scan can clear it.
- `miramedia/imports/repository.py`: a job that runs again after a crash finds its own start time and stops as a duplicate. The row shows "Importing" for up to 6 hours.
- `miramedia/imports/queue/sync.py`: a rebuild collects its items before it takes the advisory lock. An old result can replace a newer row and bring back a finished item. `miramedia/imports/queue/refresh.py` has the same order.
- `miramedia/imports/archive_publication.py`: `list_importable_files` ignores loose files when one complete container exists. A test pins this rule. A release with a loose video and an archive of subtitles loses its video.
- `miramedia/imports/archive_publication.py`: `_rmdir_open_directory` calls `rmdir` on `.`. The system refuses this call with "Invalid argument". Empty `.mm-quarantine-<hex>` folders stay on disk.
- `miramedia/movies/service.py`: the movie import runs file discovery on the event loop. The show import uses a thread. The early exits of both imports, for example when no video exists, skip the history row.
- `miramedia/torrents/service.py`: `reset_import_status` also resets imported file rows. It keeps `attempt_count`, so the next automatic delay stays long.
- `miramedia/torrents/integrity.py`: the audit has a shorter list of video extensions than the import. It never checks `.flv`, `.mpg`, `.mpeg`, `.m2ts`, `.vob`, and `.iso` files.
- `miramedia/library_watcher.py`: the watcher ignores `show_directory` and `movie_directory`. It stops when only the default roots are set.
- `miramedia/imports/repository.py`: `/api/v1/imports/scan/cache` also deletes queued rows and does not reset `import_batch`.
- `miramedia/imports/repository.py`: `delete_scan_cache_entry` accepts a queued row and does not reset `import_batch`. An ignore action on such a row can leave an old total.
- `miramedia/imports/service.py`: the ignore action on a torrent deletes its queue rows without the advisory lock that all other queue writes take.
- `miramedia/imports/tasks.py`: automatic import does not check if the scan row is `queued`. A scan and a manual import can process the same folder at the same time.
- `miramedia/shows/service.py` and `miramedia/movies/service.py`: the delete methods do not clear the disk scan cache. The show service can report a deleted episode file as present for up to `MIRAMEDIA_DISK_SCAN_CACHE_TTL` seconds.
- `miramedia/imports/repository.py`: `add_ignored_path` reads and then inserts. Two equal requests at the same time can fail on the unique constraint.
- `miramedia/imports/queue/sync.py`: the advisory lock key `4871260043` is also the schema lock in `miramedia/task_runtime.py` and the promotion lock in `miramedia/auth/startup_migrations.py`. Unrelated work can wait for each other.
- `miramedia/disk_scan.py`: no code uses `DISK_SCAN_CONCURRENCY`. The variable `MIRAMEDIA_DISK_SCAN_CONCURRENCY` has no effect, although `web/content/docs/advanced-features/environment-variables.mdx` and the performance guide describe it.
- `miramedia/imports/schemas.py`: the field `source_dir` of an imported item is never filled.
- `miramedia/imports/router.py`: the resolve route holds business rules and creates HTTP errors itself. Other domains do this in the service.
- `miramedia/shows/service.py` and `miramedia/movies/service.py`: a scan import renames the source folder to `.<name>` before it imports the files. A failed import does not undo the rename. The stored path then does not exist, so a new Import request returns 404, and a later scan does not find the hidden folder.
- `miramedia/imports/files.py`: `rename_media_slot` only logs a failed rename. The import of a renamed copy still updates the file row to the new name, so the row can name a file that does not exist.
- `miramedia/torrents/route_orchestration.py`: `map_torrent_files` does not pass the ID of the existing file row to the import. A manual map creates a new row or updates a duplicate, and the failed row of the download stays. The map writes no history row and does not update the import queue.

### Not verified

- Not verified: a manual torrent retry and a sweep can import the same torrent at the same time. The retry job takes no scheduler lock and no claim, and the code has no other guard. The result of such an overlap was not tested.
- Not verified: the result of a cancelled scan import while a file copy runs in a thread.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-IMP-01 | Recover a library scan after its worker stops. An operating system file lock must cover scan imports and manual imports until the file work ends. File work must finish safely after a cancel. `scan_run` must record which run owns it. Only then can a new worker take over a stale scan. The first safety check failed, so the build is blocked. | Candidate | Design 636 (local plan) |
| FUT-IMP-02 | Order queue writes so that an old read cannot replace newer data. The reads include slow file and client calls, so the lock cannot cover them without a new protocol. The investigation is blocked. | Candidate | Plan 593 (local plan), audit of 2026-10-02 |
| FUT-IMP-03 | Finish the retry change. A file without a match stops automatic retries after 5 attempts. I/O failures continue. The code, tests, and docs are in the working tree. | Planned | Working tree |
| FUT-IMP-04 | Finish the file name change for titles with a dot, such as "Dr. Test Show". The code and tests are in the working tree. | Planned | Working tree |
| FUT-IMP-05 | Use one pipeline for the import of a single file. The episode and movie versions are separate today, so each fix needs two changes. Tests must pin the behavior first. | Candidate | Plan 511 (local plan) |
| FUT-IMP-06 | Move the rules of the resolve route into the service and use domain errors. | Candidate | Plan 552 (local plan) |
| FUT-IMP-07 | Start an import when a download client reports a finished download. An earlier review dropped this idea and chose faster polling. | Candidate | Import system notes (local plan) |
| FUT-IMP-08 | Compare a Sonarr or Radarr library with MiraMedia offline and show a report. The tool must only compare. It must not write to a library. It needs a fixed JSON export format and real sample exports. The current decision is not to build it. | Candidate | Design 579 (local plan) |
| FUT-IMP-09 | Schedule hour intervals above 23 correctly, so that the integrity audit can run weekly. | Proposal | Defect in this spec |
| FUT-IMP-10 | Keep loose files when a release also has an extracted archive, or limit the container rule to archives that contain a video. | Proposal | Defect in this spec |

The server-side import search of design 662 is complete. REQ-IMP-122 to REQ-IMP-126 describe it.

Open questions:

- How much of design 636 is still necessary now that DBOS runs an interrupted job again?
- Is the file lock practical on network file systems, where many libraries are stored?
- Does a very large queue need a search index? No index exists now.
- Must the type filter and select-all work across all pages of a search? They cover one page now.
- Must an `ambiguous` movie continue to retry automatically? The result does not change while the files are the same.
- Do user demand and sample exports justify a new look at design 579?
