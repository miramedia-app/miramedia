# Downloads

| | |
|---|---|
| Status | Shipped. Movie quality upgrades and the file integrity audit are off by default. |
| Code | `miramedia/torrents/`, `web/src/app/(dashboard)/dashboard/torrents/`, `web/src/components/torrents/`, `web/src/components/download-dialogs/`, `web/src/components/acquisition/` |
| API prefix | `/api/v1/torrents` |
| Baseline | Version 1.2.0 |

## Purpose

The downloads domain gets releases onto the disk. It sends a chosen release to a download client, links the download to a show or a movie, and follows the download until it is finished. It rejects releases that contain no real video. It then hands the finished files to the import sweep. It also searches on its own for missing episodes and movies.

## Scope and ownership

This domain owns `miramedia/torrents/`:

- The download client interface, the four clients, and client selection.
- The tables `torrent`, `torrent_block`, `torrent_history`, and `manual_parse_token`.
- The unified search and download routes, manual add, pause, resume, retry, and delete.
- Release screening and the list of blocked releases.
- The rules for a path on disk that comes from a torrent title.
- Media probing with ffprobe (`miramedia/torrents/mediainfo.py`) and quality labels (`miramedia/torrents/quality_naming.py`).
- The SHA1 integrity audit of imported files (`miramedia/torrents/integrity.py`).

This domain does not own these parts:

| Part | Owner |
|---|---|
| Shows, movies, seasons, episodes, the file rows `episode_file` and `movie_file`, skip flags, and the code of automatic download in `miramedia/media_service.py` and `miramedia/movies/quality_upgrades.py` | [Library](library.md) |
| Indexer search, scoring, and the evaluator behind Diagnose | [Indexers](indexers.md) |
| File import, retry rules per file, and the Imports page | [Imports](imports.md) |
| Release feeds, which never download | [Feeds](feeds.md) |
| The approval and fulfilment of requests | [Requests](requests.md) |
| Notification providers and the event stream | [Notifications and events](notifications-and-events.md) |
| The Status page that shows blocked releases and integrity results | [System](system.md) |
| The task runtime and lanes | [Background jobs](../background-jobs.md) |

The routes `/api/v1/shows/{show_id}/torrents` and `/api/v1/movies/{movie_id}/torrents` return the downloads of one title. [Library](library.md) owns them.

## Concepts

| Term | Meaning |
|---|---|
| Release | One result from an indexer. It has a title, a size, a quality, and a download URL. |
| Torrent | One row in the table `torrent`. The name also covers a Usenet job. The column `usenet` tells the two apart. |
| Download client | The program that transfers the data: native, qBittorrent, Transmission, or SABnzbd. |
| Info-hash | The 40-character identifier of a torrent. For a Usenet job the same column holds the SABnzbd job ID. |
| Link | An `episode_file` or `movie_file` row that points at a torrent. |
| Variant | A free text tag. It lets one title hold two files of the same quality. |
| Meaningful video | A video file that is large enough to be the real content. |
| Preflight | The checks that run before the release goes to the client. |
| Post-add verifier | The check that waits for the file list of a magnet after the client accepted it. |
| Completion gate | The content check that the completion detector runs before it saves the status `finished`. |
| Blocked release | An info-hash in the table `torrent_block`. Some screens say "deny-list". |
| Backoff | A time before which automatic download does not search again for a title. |
| Completed root | The effective completed directory: `[misc] completed_torrent_path`, or `[misc] torrent_directory` when the first key is empty. |
| Incomplete root | `[misc] incomplete_torrent_path`. Only the native client uses it. |

## Data model

The models are in `miramedia/torrents/models.py`. The enums are in `miramedia/torrents/schemas.py`.

### Table `torrent`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Identifier | Primary key |
| `status` | enum `TorrentStatus` | Last persisted state | Not null, index `ix_torrent_status`, partial index `ix_torrent_status_active` for rows that are not `finished` |
| `title` | string | Release title. The save directory name comes from it. | Not null |
| `quality` | enum `Quality` | `uhd` 1, `fullhd` 2, `hd` 3, `sd` 4, `unknown` 5 | Not null |
| `hash` | string, 255 | Info-hash, or the SABnzbd job ID | Unique. Check `torrent_hash_length`: 40 characters for a torrent, not empty for Usenet |
| `usenet` | boolean | True for a Usenet job | Not null |
| `created_at` | timestamp with time zone | Time of the row | Default now, index `ix_torrent_created_at_desc` and `ix_torrent_created_at_id_desc` |

Progress, peers, seeds, and speed are not columns. The service reads them from the client.

`episode_file` and `movie_file` point at `torrent.id`. The foreign key uses `ON DELETE SET NULL`.

#### States of a torrent

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| `downloading` (2) | The client transfers, checks, allocates, or queues the data | `finished`, `paused`, `error` | The download flow, a resume, a status refresh |
| `finished` (1) | The data is complete and in place | None in normal flow. A status refresh can write another client state. | The application, when the transfer is complete |
| `paused` (3) | A user paused the download | `downloading` | The pause route sets it. The resume route clears it. |
| `error` (4) | The client reports a failure | Any state that a later refresh reads | A status refresh |
| `unknown` (5) | The client does not know the job, or the state is not clear | Any state that a later refresh reads | A status refresh, only when the state was already `unknown` or the row is new |

```mermaid
stateDiagram-v2
    [*] --> downloading: download and link
    downloading --> finished: transfer is complete
    downloading --> paused: user pause
    paused --> downloading: user resume
    downloading --> error: client reports a failure
    error --> downloading: refresh reads a new state
    downloading --> [*]: screening removes the release
    finished --> [*]: cleanup after import, or user delete
```

`PATCH /api/v1/torrents/{torrent_id}/status` writes the state that the request names.

### Table `torrent_block`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `info_hash` | string | Blocked info-hash, trimmed and in lower case | Primary key |
| `title` | text | Release title at the time of the block | Nullable |
| `reason` | text | `no_meaningful_video`, `user_blocked`, or the default `no_video_files` | Not null |
| `blocked_at` | timestamp with time zone | Time of the block | Not null |

`no_meaningful_video` comes from screening. `user_blocked` comes from a delete with the block option, on a torrent or on a library file.

### Table `torrent_history`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Identifier | Primary key |
| `torrent_id` | UUID | The torrent, also after its row is deleted | No foreign key |
| `info_hash` | string, 40 | Info-hash. Null for Usenet. | Partial unique index `uq_torrent_history_info_hash` |
| `title`, `quality`, `usenet` | as in `torrent` | Copy of the release data | |
| `media_type`, `media_id`, `media_name`, `media_year` | mixed | Copy of the linked title | |
| `outcome` | string, values of `TorrentHistoryOutcome` | See the state table | Not null, index |
| `files` | JSONB | File detail at import time | Not null, default is an empty list |
| `files_total`, `files_imported` | integer | Import counts | |
| `import_error` | text | Last import error | Nullable |
| `created_at` | timestamp with time zone | Time of the first download | |
| `imported_at` | timestamp with time zone | Time of the import | Nullable, descending index |
| `removed_at` | timestamp with time zone | Time at which the torrent row was deleted | Nullable |

| Outcome | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| `downloaded` | The release was linked, and the import is not complete | `imported`, `failed` | The download flow |
| `imported` | All files were imported | `failed` after a new import attempt | The import flow |
| `failed` | At least one file failed to import | `imported` | The import flow |
| `removed` | Defined in the enum | None | No code writes it. A delete sets `removed_at` and keeps the outcome. |

A new download of the same info-hash updates the descriptive columns. It keeps `outcome` and `imported_at`.

### Table `manual_parse_token`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | The download token that the client gets | Primary key |
| `payload` | JSONB | The parsed release, with its magnet URI | Not null |
| `created_at` | timestamp with time zone | Time of the parse | Index |

## Behavior

### Client selection

`DownloadManager` in `miramedia/torrents/manager.py` holds one torrent client and one Usenet client. It builds them on first use. It tries the enabled torrent clients in a fixed order. When a constructor fails, it logs the error and tries the next enabled client. A settings change calls `reset_download_manager`, which closes the clients. The next use builds them again.

| ID | Requirement |
|---|---|
| REQ-DL-001 | The manager must use at most one torrent client and at most one Usenet client. |
| REQ-DL-002 | The manager must try the torrent clients in this order: qBittorrent, Transmission, native. |
| REQ-DL-003 | The manager must try the next enabled torrent client when the constructor of one client fails. |
| REQ-DL-004 | The manager must send a Usenet release to SABnzbd only. |
| REQ-DL-005 | The manager must raise `RuntimeError` with the text "No torrent download client configured" when no torrent client exists. |
| REQ-DL-006 | The manager must raise `RuntimeError` with the text "No usenet download client configured" when no Usenet client exists. |
| REQ-DL-007 | A settings change must close the current clients and drop the manager, so that the next operation builds the manager from the new settings. The native client is an exception. See "Known gaps". |

### The client interface

`AbstractDownloadClient` in `miramedia/torrents/backends/abstract_download_client.py` defines the operations: add, remove, pause, resume, status, bulk status, file list, close, and connection check. A status is a tuple: state, progress in percent, peers, seeds, and bytes per second.

| ID | Requirement |
|---|---|
| REQ-DL-008 | An add must report if this call created the job in the client, so that a later cleanup does not remove a job that existed before. |
| REQ-DL-009 | A torrent client must reuse an existing job with the same info-hash. |
| REQ-DL-010 | A client must return `None` for the file list when it does not know the files yet. |
| REQ-DL-011 | A torrent client must place the data of a new torrent in a directory that has the name of the sanitized torrent title. SABnzbd must get the title as one safe path component (REQ-DL-146) as the job name. SABnzbd selects the directory of a Usenet job. |
| REQ-DL-012 | No client must report the state `paused`. Only the application sets that state. |

### Native client

The native client (`miramedia/torrents/backends/native.py`) runs libtorrent inside the process. It is a process singleton. It listens on all IPv4 interfaces and uses DHT and local peer discovery.

Data goes to `<incomplete root>/<title>` when the incomplete root is set. When the transfer is complete, the client moves the data to `<completed root>/<title>`. Until the move lands, the client reports `downloading` with 100 percent. It tries a move again after 60 seconds.

The client stores resume data in `<[misc] torrent_directory>/.resume_data/<hash>.fastresume`. At startup, `reconcile_resume_data` compares this data with the database.

| ID | Requirement |
|---|---|
| REQ-DL-013 | The native client must listen on the port in `[torrents.native] listen_port_start`. |
| REQ-DL-014 | The native client must apply a rate limit only when the configured value is above 0. The unit is 1024 bytes per second. |
| REQ-DL-015 | The native client must not report `finished` before the data is in the completed directory. It does not check this when the incomplete root is not set, or when it cannot resolve the save paths of the title. |
| REQ-DL-016 | The native client must wait at least 60 seconds before it repeats a move that did not land, and it must log a warning. It must not repeat a move while libtorrent still moves the data. |
| REQ-DL-017 | After a move, the native client must remove the source directory only when that directory contains no file at any depth. It must also remove empty subdirectories. |
| REQ-DL-018 | The native client must report `error` for a libtorrent error code only when the libtorrent state is not a download, metadata, check, allocate, finished, or seed state. |
| REQ-DL-019 | The native client must report `downloading` while libtorrent checks files, allocates space, or gets metadata. |
| REQ-DL-020 | A removal with data must leave the file delete to libtorrent, and then poll every 0.25 seconds for up to 10 seconds to remove the empty save directories. When the libtorrent session does not have the torrent, the client removes only empty directories, and the files stay. |
| REQ-DL-021 | The native client must never delete a directory tree that still contains files. |
| REQ-DL-022 | A removal must also delete the resume file. A removal with data must also delete the file `<completed root>/<title>.torrent`. |
| REQ-DL-023 | A save of resume data must wait at most 10 seconds for the libtorrent alerts. |
| REQ-DL-024 | A shutdown must pause the session, wait 0.5 seconds, and save the resume data. |
| REQ-DL-025 | At startup, the native client must drop resume data for a torrent that has no database row, or whose linked files are all imported. It must keep the downloaded files. |
| REQ-DL-026 | For a status read of many torrents, the native client must list the session one time, and then read the state of each torrent from that list. |

### qBittorrent client

The client (`miramedia/torrents/backends/qbittorrent.py`) logs in and logs out for each operation. It makes sure that the configured category exists.

| ID | Requirement |
|---|---|
| REQ-DL-027 | The client must add a release with the category `[torrents.qbittorrent] category_name` and a relative save path that is the sanitized title. |
| REQ-DL-028 | Before it adds a release, the client must create the category when it does not exist, and update its save path when the path is different. When qBittorrent answers 409, the client must log the error and add the release. |
| REQ-DL-029 | The client must raise `RuntimeError` when qBittorrent answers an add with a text other than "Ok.". |
| REQ-DL-030 | The client must map `allocating`, `downloading`, `metaDL`, `forcedMetaDL`, `pausedDL`, `stoppedDL`, `queuedDL`, `stalledDL`, `checkingDL`, `forcedDL`, and `moving` to `downloading`. |
| REQ-DL-031 | The client must map `uploading`, `pausedUP`, `stoppedUP`, `queuedUP`, `stalledUP`, `checkingUP`, and `forcedUP` to `finished`. |
| REQ-DL-032 | The client must map `missingFiles`, `error`, `checkingResumeData`, and each state that REQ-DL-030, REQ-DL-031, and REQ-DL-033 do not name to `error`. |
| REQ-DL-033 | The client must report `unknown` when qBittorrent does not know the info-hash, or when qBittorrent reports the state `unknown`. |
| REQ-DL-172 | When `[torrents.qbittorrent] host` starts with `http://` or `https://`, the client must use only that protocol. For a host without a protocol, the client library must find the protocol with a `HEAD` request that has no credential. The connection test must follow the same rules. |

### Transmission client

| ID | Requirement |
|---|---|
| REQ-DL-034 | The client must connect with HTTPS when `[torrents.transmission] https_enabled` is true, and with HTTP when it is false. |
| REQ-DL-035 | The client must set the download directory to `<completed root>/<title>`. |
| REQ-DL-036 | The client must map a pending check, a check, a pending download, and a download to `downloading`. |
| REQ-DL-037 | The client must map a pending seed and a seed to `finished`. |
| REQ-DL-038 | The client must map a stopped torrent to `unknown`. |
| REQ-DL-039 | The client must report `error` when Transmission gives an error code, or when the status call fails. It must report `unknown` when Transmission does not know the info-hash. |

### SABnzbd client

The client is in `miramedia/torrents/backends/sabnzbd.py`. The HTTP layer is in `miramedia/torrents/backends/sabnzbd_http.py`.

| ID | Requirement |
|---|---|
| REQ-DL-040 | The client must refuse a `[torrents.sabnzbd] host` that does not start with `http://` or `https://`. |
| REQ-DL-041 | The client must log a warning when it is built with an `http://` host that is not `localhost`, `127.0.0.1`, or `::1`, because the API key goes out without TLS. |
| REQ-DL-042 | The client must use a connect timeout of 30 seconds, and read and write timeouts of 60 seconds. It must repeat a failed connection once. It must not repeat a request that fails after the connection. |
| REQ-DL-043 | The client must refuse HTTP redirects, because the API key is in the request. |
| REQ-DL-044 | The client must not put the request URL in an error. It must cut an error text from SABnzbd at 200 characters. |
| REQ-DL-045 | The client must raise `RuntimeError` when SABnzbd accepts a URL but returns no job ID. |
| REQ-DL-046 | The client must look for a job in the queue first, and then in the history. It must use only a row with the ID of the job. It must not show the status of another job. |
| REQ-DL-047 | The client must map `Downloading`, `Queued`, `Paused`, `Extracting`, `Moving`, and `Running` to `downloading`, `Completed` to `finished`, `Failed` to `error`, and other values to `unknown`. |
| REQ-DL-171 | A delete of a Usenet job must remove the job from the queue, or from the history when the queue does not have it. When SABnzbd refuses the delete or still keeps the job, the delete must fail and the row must stay. The files of a completed job must stay on the disk, and the operator deletes them. |
| REQ-DL-173 | The client must check the certificate of an `https://` host when `[torrents.sabnzbd] verify_tls` is true, which is the default. It must skip the check when the value is false. The connection test must follow the same rule. |

### Unified search

One search serves shows and movies. The dashboard uses the stream route. Each indexer source sends its results as soon as they are ready. See [Indexers](indexers.md) for sources and scoring.

1. The client sends the media type, the media ID, and optionally a season, an episode, a custom query, qualities, and codecs.
2. The orchestrator in `miramedia/torrents/search_stream.py` starts the search and reads partial results.
3. It removes duplicates by download URL, applies the option filters, and saves each chunk in the table `indexer_query_result`.
4. It sends a `results` event for each chunk, and one `done` event at the end.

| ID | Requirement |
|---|---|
| REQ-DL-048 | `GET /api/v1/torrents/search` must search season 1 when the request for a show has no `season_number`, or has `season_number` 0 without an `episode_number`. A `query_override` replaces the season search. |
| REQ-DL-049 | An episode search must need both `season_number` and `episode_number`. |
| REQ-DL-050 | A `quality` or `codec` filter must keep a result when its title contains a keyword of at least one selected option, as a whole word. When the request has both filters, the title must match both. |
| REQ-DL-051 | The stream must save a chunk before it sends it, so that the client can download any result that it shows. When the save fails, the stream logs the error and still sends the chunk. See "Known gaps". |
| REQ-DL-052 | The stream must hold at most 50 queued chunks. It must drop the oldest chunk when the queue is full. |
| REQ-DL-053 | The stream must cancel the search and drop later results when the client disconnects. An indexer request that already runs in a worker thread continues until its own time limit. |
| REQ-DL-054 | A search response must not contain the download URL. |

### Diagnose a search

`POST /api/v1/torrents/acquisition-explanations` runs one plain search and reports why the evaluator kept or rejected each release. The evaluator and the report are part of [Indexers](indexers.md).

| ID | Requirement |
|---|---|
| REQ-DL-055 | The route must accept only a session: the session cookie or a session JWT as a bearer token. It must reject an API token with 403. |
| REQ-DL-056 | The request must name a movie, or a show with `season_number` 1 or higher and an optional `episode_number` of 1 or higher. A movie request must not have a season or an episode. |
| REQ-DL-057 | A user must have at most one running explanation in one process. A second request must get 429 with `explanation_in_progress`. |
| REQ-DL-058 | The route must stop after 180 seconds and return 504 with `explanation_timeout`. |
| REQ-DL-059 | The route must return 500 with `explanation_failed` for other failures, and log only the exception class. An unknown title gets 404, and a client disconnect ends the request with 499. |
| REQ-DL-060 | The route must never start a download. |

### Download and link

`TorrentService.download_and_link` in `miramedia/torrents/service.py` is the only path that starts a download. The search dialog, manual add, and automatic download all use it. The steps show the flow of a torrent.

1. Check that a target is wanted. The flow stops when no target is wanted.
2. Run the preflight checks.
3. Release the database session. Send the release to the client.
4. Check the info-hash that the client returned against the blocked releases.
5. Save the `torrent` row. If the row exists, keep it.
6. Pause the job when this attempt created it.
7. Create the links. A show release links each episode that its title names. An episode with a skip flag gets no link. A season pack links each episode of the season that has no skip flag. A movie release links the movie.
8. Write the history row.
9. Resume the job, unless the user paused it in the meantime.
10. Start the post-add verifier.

| ID | Requirement |
|---|---|
| REQ-DL-061 | The service must return 409 when no target of the release is wanted. This is the case when all targets have a skip flag, when the title names no season, or when the season has none of the named episodes. An explicit episode target (REQ-DL-096) does not need a season in the title. |
| REQ-DL-062 | The service must release the database session before it fetches a `.torrent` file and before it adds a release to a client. |
| REQ-DL-063 | The service must check the blocked releases again with the info-hash that the client returned. It must remove the job when it is blocked and this attempt created it. |
| REQ-DL-064 | The service must keep the existing `torrent` row when the info-hash is already known. |
| REQ-DL-065 | The service must pause a new job before it creates the links, and resume it after the links are saved. It must not resume the job when the user paused it in the meantime. |
| REQ-DL-066 | The service must return 409 when each wanted target already has a file row with the same quality and variant. When only some episodes have one, the service must link the other episodes. |
| REQ-DL-067 | The service must return 404 when the show does not have the season that the release names. |
| REQ-DL-068 | When a release names some episodes that the season has and some that it does not have, the service must ignore the missing ones and log a warning. When the season has none of them, REQ-DL-061 applies. |
| REQ-DL-069 | A link to a torrent must store the info-hash in `source_info_hash`. A link to a Usenet job must store null. The manual map is an exception. See "Known gaps". |
| REQ-DL-070 | A failed link must remove only the links that this attempt inserted. |
| REQ-DL-071 | A failed link must remove the client job only when this attempt created both the job and the row, and no other link exists. |
| REQ-DL-072 | The service must remove a new client job when the database write of the `torrent` row fails. |
| REQ-DL-073 | The service must publish `torrent.created` when it inserts a row. |
| REQ-DL-074 | A request with `library` must set the library of the title before the download. It must not move files that exist. The value must be `Default` or a configured library name. Another value must get 400. |
| REQ-DL-075 | `quality_override` in a download request must set the quality of the file row at the link step. The import then replaces it with the quality from the video height. When the probe finds no height, the import uses the file name, and the result can be `unknown`. |

### Manual add

A superuser adds a magnet link or a `.torrent` file in two calls.

1. `POST /api/v1/torrents/manual/parse` reads the input, converts a file to a magnet URI, and saves it under a new token.
2. The response has the token, the parsed title, quality, seasons, episodes, and the candidate titles with a confidence. `find_candidate_media_matches` in `miramedia/imports/matching.py` makes the fuzzy match.
3. `POST /api/v1/torrents/manual/download` sends the token and the chosen title. It takes the token from the database, saves the release as an indexer result, and runs the download flow.

| ID | Requirement |
|---|---|
| REQ-DL-076 | The parse route must return 400 when the request has no `magnet_link` and no `torrent_file`. |
| REQ-DL-077 | The parse route must return 413 for a file larger than 5 MiB. |
| REQ-DL-078 | The parse route must return 400 with a fixed text when it cannot read the input. |
| REQ-DL-079 | The parse route must compare the title with all shows and movies in the library. |
| REQ-DL-080 | A token must work once and only for 30 minutes after the parse (`MANUAL_PARSE_TOKEN_TTL_MINUTES`). The service must delete it and read it in one statement. |
| REQ-DL-081 | The download route must return 404 for a token that does not exist or that is older than 30 minutes. |
| REQ-DL-082 | The parse response must not contain the magnet URI. |

### Automatic download

Two tasks search for missing media. The code is in `miramedia/media_service.py`, which [Library](library.md) owns. This section states the behavior.

A title is a candidate when it has no skip flag and continuous download is on. The value on the title wins. A null value uses `[misc] continuous_download`. The same search runs directly after a user adds a title, and after a request is approved. The weekly metadata refresh also runs it.

For a show, the search works on one season at a time:

1. Stop when the show is in backoff, or when a linked torrent is not fully imported.
2. Collect the missing episodes. Exclude skipped seasons, skipped episodes, episodes with a future air date, and episodes that have a file row or a file on disk.
3. Exclude a season after the latest season with an aired episode. The first regular season always stays.
4. When more than half of the season is missing, look for a season pack. Season 0 never uses a pack.
5. Otherwise, or when no pack works, search each episode.
6. Take the first release that passes the checks.

For a movie, the search stops for a future release date, a backoff, or a file row that points at a torrent.

| ID | Requirement |
|---|---|
| REQ-DL-083 | A value on the title must win over `[misc] continuous_download`. |
| REQ-DL-084 | One run must start at most 5 downloads for one show, and at most 1 for one movie. |
| REQ-DL-085 | A show with a linked torrent that is not fully imported must not start a new download. |
| REQ-DL-086 | A movie with a file row that points at a torrent must not start a new download. |
| REQ-DL-087 | The search must request a season pack only when the missing episodes are more than half of the season, and the season is not 0. |
| REQ-DL-088 | The search must remove a release with a blocked info-hash in its magnet link before it selects one. A blocked release with a `.torrent` URL stays in the list, and the add rejects it. |
| REQ-DL-089 | The search must try the next release when one fails with `NoVideoFilesError` or `UnsafeTorrentTitleError`. Another error must end the attempt. |
| REQ-DL-090 | When a search finds only blocked releases or releases with an executable title, the title must go into backoff for the larger of 12 hours and two times `[misc] auto_download_interval_hours`. For a show, this applies only when no search of the run found a usable release. A quality upgrade search must not set the backoff. |
| REQ-DL-091 | The backoff must clear for a show when a download starts, and for a movie when a usable release exists. |
| REQ-DL-092 | A movie search must drop a release whose quality already has a file row with an empty variant. |
| REQ-DL-093 | Two runs for the same title in one process must not overlap. The second run must stop. |
| REQ-DL-094 | A started automatic download must send the notification "Auto-download started". A quality upgrade must send the notification of REQ-DL-103 instead. |
| REQ-DL-095 | A failure for one title must not stop the run for the other titles. |
| REQ-DL-096 | An automatic download of a Season 0 episode must link that exact episode, because the title of a special often has no episode number. |

### Quality upgrades

An upgrade is an automatic download for a movie that already has a file. It is off by default. The rules are in `miramedia/movies/quality_upgrades.py`. [Library](library.md) owns the movie fields.

The ladder is `uhd`, `fullhd`, `hd`, `sd`. The code compares resolution only. It does not compare codec, HDR, or source.

| ID | Requirement |
|---|---|
| REQ-DL-097 | The value `quality_upgrades` on the movie must win over `[misc] quality_upgrades`. A null value must use the global value. |
| REQ-DL-098 | The cutoff must come from the first of these that maps to a quality: `upgrade_until_quality` on the movie, `[misc] upgrade_until_quality`, the first enabled quality option, `fullhd`. |
| REQ-DL-099 | The search must compare a release with the best quality of the files on disk. |
| REQ-DL-100 | The search must not run when the best quality on disk is `unknown`, or is at or above the cutoff. |
| REQ-DL-101 | A release must be better than the best file and must not be above the cutoff. A release with `unknown` quality must be rejected. |
| REQ-DL-102 | An upgrade must keep the old file. When a custom movie file template gives the old file and the new file the same name, the new file replaces the old file. See REQ-LIB-175 in [library](library.md). |
| REQ-DL-103 | A started upgrade must send the notification "Quality upgrade started". |

### Screening

Screening looks for fake and harmful releases. The gates are in `miramedia/torrents/screening.py`. The content rules are in `miramedia/torrents/inspection.py`. Usenet jobs skip the gates before the add.

| Gate | Time | Check | Metric label |
|---|---|---|---|
| Title filter | Before a release is selected | Executable token in the title, or a magnet with a blocked info-hash | None |
| Preflight title | Before the add | Executable token in the title | `preflight_title` |
| Preflight block list | Before the add | Blocked info-hash | `preflight_denylist` |
| Preflight content | Before the add, for a `.torrent` file | Meaningful video | `preflight_no_video` |
| Post-add block list | After the add | Blocked info-hash from the client | None |
| Post-add verifier | After the add | Meaningful video | `post_add_verifier` |
| Completion gate | Before the detector saves `finished` | Meaningful video | `completion_gate` |

The metric is `torrent_screening_rejections` with the label `gate`.

| ID | Requirement |
|---|---|
| REQ-DL-104 | The title check must reject a title that has one of these as a separate token: `exe`, `msi`, `lnk`, `pif`, `vbs`, `vbe`, `jse`, `wsf`, `wsh`, `ps1`, `cmd`, `apk`. |
| REQ-DL-105 | A video of 50 MiB or more must count as meaningful video, whatever its name is. REQ-DL-106 is the only exception. |
| REQ-DL-106 | When a file with a suspicious suffix has 50 MiB or more, a video with the stem `readme` must not count as meaningful video. The comparison must ignore case. |
| REQ-DL-107 | A release without a video file, or with only samples of less than 50 MiB, must not count as a release with meaningful video. |
| REQ-DL-108 | The suspicious suffixes must be `.exe`, `.msi`, `.lnk`, `.pif`, `.scr`, `.bat`, `.cmd`, `.com`, `.vbs`, `.vbe`, `.js`, `.jse`, `.wsf`, `.wsh`, `.ps1`, `.jar`, and `.apk`. |
| REQ-DL-109 | The log warning about suspicious files must give the title of the release and the number of the files. |
| REQ-DL-110 | The title check of preflight must run before the service fetches a `.torrent` file. |
| REQ-DL-111 | Preflight must block the info-hash of a release that has no meaningful video, and return 422. |
| REQ-DL-112 | The post-add verifier must ask the client for the file list after the add, and must check the list that the client returns. |
| REQ-DL-113 | The completion gate must run before the detector saves the status `finished`. |
| REQ-DL-114 | The completion gate must check the file list that the client returns. |
| REQ-DL-115 | A rejection by the post-add verifier or the completion gate must block the info-hash, delete the links, remove the job with its data, and delete the `torrent` row. A failure of one step must not stop the next steps. |
| REQ-DL-116 | A rejection by the post-add verifier or the completion gate must publish `torrent.deleted` and `torrent.screened`, and send the notification "Download removed by screening" to the external notification providers. The in-app notification list does not get it. See "Known gaps". |

### Blocked releases and unblock

| ID | Requirement |
|---|---|
| REQ-DL-117 | A block must store the info-hash in lower case without spaces. A second block of the same info-hash must change nothing. |
| REQ-DL-118 | A blocked release must not appear in automatic selection when its URL is a magnet. A blocked `.torrent` URL must fail in preflight or in the check after the add (REQ-DL-063). |
| REQ-DL-119 | `GET /api/v1/torrents/blocks` must return the newest block first. |
| REQ-DL-120 | `DELETE /api/v1/torrents/blocks/{info_hash}` must accept 40 or 64 hexadecimal characters, and return 204 also when no block exists. |
| REQ-DL-121 | An unblock must not start a search or a download. |

### Status refresh and completion

The list route asks the client for live values. The detector task finds finished downloads each minute.

1. `detect_finished_downloads_task` reads the rows with the status `downloading` or `unknown`.
2. It reads the live state from the client.
3. It runs the completion gate for each finished torrent.
4. It saves the status `finished`.
5. It enqueues `import_all_movie_torrents_task` and `import_all_show_torrents_task`.

Each route with `{torrent_id}` in its path, except the delete route, loads the download with `torrent_dep` in `miramedia/torrents/dependencies.py`. This dependency reads the download and its live status before the route does its work.

| ID | Requirement |
|---|---|
| REQ-DL-122 | A refresh must keep the status `paused`. It must update only the live values. |
| REQ-DL-123 | A refresh must not replace a known status with `unknown`. |
| REQ-DL-124 | A refresh that saves the row must publish `torrent.updated`. The refresh of a list must not save rows. The detector saves `finished` without this event. |
| REQ-DL-125 | The detector must not read rows with the status `paused`, `error`, or `finished`. |
| REQ-DL-126 | One status read of a list must read at most `MIRAMEDIA_TORRENT_RPC_CONCURRENCY` torrents from an external client at the same time. The default is 10 and the minimum is 1. Two list reads at the same time do not share the limit. |
| REQ-DL-127 | The list route without `limit` must return all rows from the database, without client calls unless `live=true`. An `offset` must drop the first rows of the answer. |
| REQ-DL-128 | The list route with `limit` must accept 1 to 500 rows, use live values unless `live=false`, and return `X-Total-Count`. It must return `X-Next-Cursor` when more rows exist. |
| REQ-DL-129 | The list route with `limit` must sort by `created_at` and `id`, newest first. A cursor that it cannot read must get 400. Without `limit`, the order is not defined. |
| REQ-DL-130 | `GET /api/v1/torrents/count` must count the rows that are not `finished`. |

### Pause, resume, and retry

| ID | Requirement |
|---|---|
| REQ-DL-131 | A pause must save `paused` after the client accepted the call. |
| REQ-DL-132 | A resume must save `downloading` and then read the live state. |
| REQ-DL-133 | `POST /api/v1/torrents/{torrent_id}/retry` must pause and then resume the job in the client. It must not download the release again. |

### Hand-off to imports

The import sweep reads the rows with the status `finished`. [Imports](imports.md) and [Library](library.md) own the import itself. This domain owns the readiness check and the manual routes.

| ID | Requirement |
|---|---|
| REQ-DL-134 | The sweep must skip a torrent whose links are all imported. |
| REQ-DL-135 | A torrent with a failed import must wait `min(2^(attempts - 1), 120)` minutes. The service must use the highest attempt count of the files that can retry on their own. |
| REQ-DL-136 | A file with the status `failed_no_match` must not start a retry on its own after 5 attempts. A file with another failure must continue to retry. A retry covers all files of the torrent, so another file can cause a new attempt for the stuck file. |
| REQ-DL-137 | A torrent with a file that has no attempt yet must be due at once. |
| REQ-DL-138 | A manual retry of an import must reset each linked file to pending and run the import at once. It must not reset the attempt count. |
| REQ-DL-139 | A bulk retry must accept 1 to 500 torrent IDs, process each ID once, and continue after a failure. |
| REQ-DL-140 | A manual map must reject a source path that resolves outside the torrent directory. |
| REQ-DL-141 | A manual map must count the mapped, skipped, and failed files, and return an error text for a failed file. It must continue after a failure. |
| REQ-DL-142 | After an import from the torrent flow that imported all linked files, the service must remove the job, its data, and its row when `[misc] cleanup_after_import` is true. When the client call fails, the service must log the error and keep the row. A manual map does not run this cleanup. The files of a completed Usenet job stay on the disk (REQ-DL-171). |

### Source directory lookup

`get_torrent_filepath` in `miramedia/torrents/paths.py` finds the downloaded files of a torrent.

| ID | Requirement |
|---|---|
| REQ-DL-143 | The lookup must search the completed root only. |
| REQ-DL-144 | The lookup must try the title as a path component (REQ-DL-147), then the sanitized title, then a fuzzy match. It must do this first for directories that contain a file, and then for all directories. |
| REQ-DL-145 | A fuzzy match must share at least 60 percent of the words of the title, without quality and codec words. When both names have season or year markers, they must share at least one marker. |
| REQ-DL-146 | The service must use a torrent title in a path only as one safe path component. It must reject an empty title, control characters, path separators, an absolute path, a Windows drive prefix (one letter and a colon), Windows device names, `.`, `..`, `.resume_data`, and a trailing dot or space. The add of a Usenet release must use the same rule. The API must return 422 with a fixed text. |
| REQ-DL-147 | The service must remove angle brackets, colons, double quotes, vertical bars, question marks, and asterisks from the directory name. |

### Delete

A delete removes the working copy of the client. Library files stay, because an import makes a hard link or a copy.

| ID | Requirement |
|---|---|
| REQ-DL-148 | `DELETE /api/v1/torrents/{torrent_id}` must return 204 when the row does not exist. |
| REQ-DL-149 | A delete must remove the job and its data from the client. Exception: the files of a completed Usenet job stay on the disk (REQ-DL-171). A `RuntimeError` from the client does not stop the delete, so the row goes away and the job can remain. Each other client error must stop the delete and keep the row. |
| REQ-DL-150 | A delete with `block_hash=true` must block the info-hash of a torrent with the reason `user_blocked`. A hash that is already blocked keeps its old reason. For a Usenet job, the stored value is the job ID. A failed block must not stop the delete. |
| REQ-DL-151 | A delete must remove the links that are not imported. It must keep the imported links and set their torrent to null. |
| REQ-DL-152 | A delete must set `removed_at` in `torrent_history` and publish `torrent.deleted`. |
| REQ-DL-153 | When a user deletes the last file row of a torrent, the service must remove the job, its data, and its row. |
| REQ-DL-154 | At startup, the application must delete each `torrent` row that has no link. |

### Integrity audit

The audit finds library files whose content changed. It is off by default. The code is in `miramedia/torrents/integrity.py` and `miramedia/scheduler_tasks/integrity.py`.

| ID | Requirement |
|---|---|
| REQ-DL-155 | The audit must stop at once when `[misc] integrity_check_enabled` is false. |
| REQ-DL-156 | The audit must read imported files in groups of 100, and hash at most `MIRAMEDIA_SHA1_CONCURRENCY` files at the same time. The default is 4. |
| REQ-DL-157 | The audit must store the SHA1 of a file that has none. |
| REQ-DL-158 | The audit must write an error that starts with `sha1 mismatch` when the hash changed. It must keep the old hash. |
| REQ-DL-159 | The audit must write a result only when the row did not change since the audit read it. |
| REQ-DL-160 | A rebaseline must clear the error and the hash, so that the next audit accepts the current content. |
| REQ-DL-161 | A dismiss must clear the error and keep the hash, so that the next audit checks the file again. |
| REQ-DL-162 | The mismatch list must return 50 rows by default and at most 100. |

### Media probing and quality labels

| ID | Requirement |
|---|---|
| REQ-DL-163 | The probe must run ffprobe with a time limit of 60 seconds, and at most `MIRAMEDIA_MEDIAINFO_CONCURRENCY` probes at the same time. The default is 2. |
| REQ-DL-164 | The probe must use the file name when ffprobe is missing, fails, or gives no video height. |
| REQ-DL-165 | A height of 2000 or more must map to `uhd`, 1000 or more to `fullhd`, 700 or more to `hd`, and another height above 0 to `sd`. |
| REQ-DL-166 | File names must use the labels `2160p`, `1080p`, `720p`, and `480p`. |

### Cleanup of directories

`prune_empty_torrent_dirs_task` removes empty directories that a client left behind.

| ID | Requirement |
|---|---|
| REQ-DL-167 | The task must look only at the direct children of the completed root and the incomplete root. |
| REQ-DL-168 | The task must remove a directory only when it contains no file and its newest change is older than 24 hours. |
| REQ-DL-169 | The task must not touch the directory of a known torrent, a symbolic link, or `.resume_data`. The protection of a known torrent does not work when the path of the root contains a symbolic link. See "Known gaps". |
| REQ-DL-170 | The task must stop without a change when it cannot load the torrents. |

## API

All routes need a signed-in user. The column "Access" gives the stricter rule.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/torrents` | user | List the downloads. Query: `limit`, `offset`, `cursor`, `live`. |
| GET | `/api/v1/torrents/count` | user | Count the downloads that are not finished. |
| GET | `/api/v1/torrents/{torrent_id}` | user | Read one download with its live status. |
| DELETE | `/api/v1/torrents/{torrent_id}` | superuser | Delete a download. Query: `block_hash`, default false. |
| GET | `/api/v1/torrents/search` | superuser | Search and return all results. Query: `media_type`, `media_id`, `season_number`, `episode_number`, `query_override`, `quality`, `codec`. |
| GET | `/api/v1/torrents/search/stream` | superuser | The same search as server-sent events. |
| POST | `/api/v1/torrents/acquisition-explanations` | superuser, browser session only | Explain one search. Body: `context`, `media_id`, `season_number`, `episode_number`, `max_candidates` (1 to 50), `max_events` (1 to 200). |
| POST | `/api/v1/torrents/download` | superuser, or API token with `downloads:write` | Download a search result. Body: `indexer_result_id`, `media_type`, `media_id`, `variant`, `quality_override`, `library`. |
| POST | `/api/v1/torrents/manual/parse` | superuser | Read a magnet link or a `.torrent` file. Form: `magnet_link`, `torrent_file`. |
| POST | `/api/v1/torrents/manual/download` | superuser | Download a parsed release. Body: `download_token`, `media_type`, `media_id`, `variant`, `quality_override`, `library`. |
| POST | `/api/v1/torrents/{torrent_id}/pause` | superuser | Pause the download. |
| POST | `/api/v1/torrents/{torrent_id}/resume` | superuser | Resume the download. |
| POST | `/api/v1/torrents/{torrent_id}/retry` | superuser | Pause and resume the job. Returns 204. |
| PATCH | `/api/v1/torrents/{torrent_id}/status` | superuser | Write a status. Query: `state`. Returns 400 without it. |
| GET | `/api/v1/torrents/{torrent_id}/files` | superuser | List the files on disk with suggested targets. |
| POST | `/api/v1/torrents/{torrent_id}/map` | superuser | Import files to chosen targets. Body: `items`. |
| POST | `/api/v1/torrents/{torrent_id}/retry-import` | superuser | Reset and run the import again. |
| POST | `/api/v1/torrents/bulk-retry-import` | superuser | The same for 1 to 500 downloads. Body: `torrent_ids`. |
| GET | `/api/v1/torrents/blocks` | superuser | List the blocked releases. |
| DELETE | `/api/v1/torrents/blocks/{info_hash}` | superuser, or API token with `downloads:write` | Unblock a release. Returns 204. |
| GET | `/api/v1/torrents/integrity/mismatches` | superuser | List the files with a hash mismatch. Query: `offset`, `limit`. |
| POST | `/api/v1/torrents/integrity/{media_type}/{file_id}/rebaseline` | superuser | Accept the current content of a file. |
| POST | `/api/v1/torrents/integrity/{media_type}/{file_id}/dismiss` | superuser | Clear a mismatch. |

One more route is not in the OpenAPI document: `POST` on the path `import` under a torrent ID, for a superuser. Its query `dry_run` is true by default. It returns the import plan for each file. With `dry_run=false` it also runs the import.

Error answers:

| Status | Cause |
|---|---|
| 400 | Bad cursor, unknown library, unreadable manual input, missing `state` |
| 404 | Unknown torrent, title, season, or integrity file, or a token that is unknown or older than 30 minutes |
| 409 | File row with the same quality and variant exists, or no target of the release is wanted, or the integrity row changed |
| 413 | Upload larger than 5 MiB |
| 422 | No meaningful video, executable title, blocked release, or unsafe title |
| 429, 499, 504 | Diagnose: already running, client disconnected, time limit |
| 500 | The indexer result does not exist, no client is configured for the release type, the client refuses it, or the fetch of the `.torrent` file fails |

## Background tasks

All tasks use the lane `background`.

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `detect_finished_downloads_task` | background | `* * * * *` | Find finished downloads, screen them, save the status, and start the imports | It reads the live state again. A lock stops a second run in the same process. |
| `auto_download_missing_episodes_task` | background | `0 */N * * *`, N is `[misc] auto_download_interval_hours` | Search for missing episodes | A linked episode is no longer missing, and an unfinished torrent stops the show |
| `auto_download_missing_movies_task` | background | `0 */N * * *`, same N | Search for missing movies and upgrades | A linked movie is no longer a candidate |
| `prune_empty_torrent_dirs_task` | background | `45 3 * * *` | Remove empty download directories | It removes only empty directories |
| `save_native_resume_data_task` | background | `*/5 * * * *` | Save the resume data of the native client. It stops when the native client is off. | It writes the current state over the old file |
| `cleanup_expired_manual_parse_tokens_task` | background | `*/15 * * * *` | Delete tokens older than 30 minutes | A deleted token stays deleted |
| `verify_imported_files_task` | background | `0 */N * * *`, N is `[misc] integrity_check_interval_hours` | Run the integrity audit | It writes a row only when the row did not change |

The import tasks `import_all_movie_torrents_task` and `import_all_show_torrents_task` are in [Imports](imports.md) and [Library](library.md).

## Configuration

See [Configuration](../configuration.md) for the file format, environment variables, and runtime overrides. `[torrents]` holds only the four client sections.

| Key | Default | Effect |
|---|---|---|
| `[torrents.native] enabled` | `false` in code, `true` in `config.example.toml` | Turns on the native client |
| `[torrents.native] listen_port_start` | `6881` | Listen port |
| `[torrents.native] max_download_rate` | `0` | Limit in KB per second. 0 is no limit. |
| `[torrents.native] max_upload_rate` | `0` | Limit in KB per second. 0 is no limit. |
| `[torrents.qbittorrent] enabled` | `false` | Turns on qBittorrent |
| `[torrents.qbittorrent] host` | `localhost` | Host, with or without a protocol (REQ-DL-172) |
| `[torrents.qbittorrent] port` | `8080` | Port |
| `[torrents.qbittorrent] username` | `admin` | User |
| `[torrents.qbittorrent] password` | `admin` | Password |
| `[torrents.qbittorrent] category_name` | `MiraMedia` | Category for each download |
| `[torrents.qbittorrent] category_save_path` | empty | Save path of the category, as qBittorrent sees it |
| `[torrents.transmission] enabled` | `false` | Turns on Transmission |
| `[torrents.transmission] host` | `localhost` | Host |
| `[torrents.transmission] port` | `9091` | Port |
| `[torrents.transmission] path` | `/transmission/rpc` | RPC path |
| `[torrents.transmission] https_enabled` | `true` | Uses HTTPS |
| `[torrents.transmission] username` | empty | User |
| `[torrents.transmission] password` | empty | Password |
| `[torrents.sabnzbd] enabled` | `false` | Turns on SABnzbd |
| `[torrents.sabnzbd] host` | `localhost` in code, `http://localhost` in `config.example.toml` | URL with the scheme |
| `[torrents.sabnzbd] port` | `8080` | Port |
| `[torrents.sabnzbd] api_key` | empty | API key |
| `[torrents.sabnzbd] base_path` | `/api` | API path |
| `[torrents.sabnzbd] verify_tls` | `true` | Checks the certificate of an `https://` host |
| `[misc] torrent_directory` | See [Configuration](../configuration.md) | Root for resume data. Completed root when the next key is empty. |
| `[misc] completed_torrent_path` | empty | Completed root |
| `[misc] incomplete_torrent_path` | `/data/torrents/incomplete` | Working directory of the native client. Empty turns the move off. |
| `[misc] continuous_download` | `true` | Global default for automatic download |
| `[misc] auto_download_interval_hours` | `1` | Hours between two automatic searches |
| `[misc] download_specials` | `false` | Controls the default for Season 0. See [Library](library.md). |
| `[misc] quality_upgrades` | `false` | Global default for movie upgrades |
| `[misc] upgrade_until_quality` | not set | Global cutoff, as the name of a quality option |
| `[misc] cleanup_after_import` | `true` | Removes the job and its data after a full import. The files of a completed Usenet job stay (REQ-DL-171). |
| `[misc] import_sweep_interval_minutes` | `5` | Minutes between two import sweeps |
| `[misc] integrity_check_enabled` | `false` | Turns on the audit |
| `[misc] integrity_check_interval_hours` | `168` | Hours between two audits. See "Known gaps" for values above 23. |

Three environment variables set limits: `MIRAMEDIA_TORRENT_RPC_CONCURRENCY` (10), `MIRAMEDIA_MEDIAINFO_CONCURRENCY` (2), and `MIRAMEDIA_SHA1_CONCURRENCY` (4).

The fetch of a `.torrent` file uses `[indexers] timeout_seconds`.

## User interface

### Torrents page

The route `/dashboard/torrents` is in `web/src/app/(dashboard)/dashboard/torrents/page.tsx`. The sidebar shows it to superusers.

- The list shows the linked title, type, season and episode, quality, progress, and status. An active row shows speed, seeds, and peers. Another row shows the number of imported files.
- The page asks for 50 rows with live values. It polls every 5 seconds while a row downloads, and every 60 seconds otherwise. Torrent events refresh it earlier.
- A search loads all rows from the database and filters them in the browser. Sort, filters, and groups are available only when the browser has all rows.
- A superuser can pause, resume, retry, and delete a row. Pause, resume, and delete also work on a selection.
- The delete dialog has the option "Add to deny-list".

### Add Torrent dialog

`web/src/components/torrents/add-torrent-dialog.tsx` has three steps.

1. Enter a magnet link or select a `.torrent` file.
2. Select one of the matched titles. Set the quality and the variant. The first match is selected.
3. When no title fits, search the metadata providers and add a new title. A title that is queued needs a new start of the dialog.

### Search and download dialog

`web/src/components/download-dialogs/download-media-dialog.tsx` opens from the actions menu of a title and from the season and episode rows.

- The user can search one movie, one season, one episode, several seasons, or several episodes.
- The user can filter by quality and codec, and can enter a custom query. A custom query is not available for a selection of several items.
- Results arrive while the search runs. The dialog removes results with the same title and size. It sorts by score, then Usenet first, then seeders or age, then size.
- A 409 answer shows the advice to use a variant.
- "Diagnose" opens the report in `web/src/components/acquisition/acquisition-explanation.tsx`. It asks for 50 candidates and 200 events. It is not available for Season 0 and for a selection of several items.

### Related screens

- The Status page lists the blocked releases and has the action "Unblock". See `web/src/app/(dashboard)/dashboard/system/status/blocked-releases-panel.tsx` and [System](system.md).
- The Status and Imports pages show integrity mismatches.
- The settings tab `web/src/app/(dashboard)/dashboard/system/settings/tabs/torrents-tab.tsx` holds the client settings, the download paths, continuous download, and the integrity audit. Each client has a connection test.

## Failure handling and invariants

These rules must stay true:

- Only `download_and_link` starts a download.
- One info-hash has one `torrent` row.
- A cleanup removes only what the failed attempt created.
- The application never deletes a directory tree of downloads itself. The client deletes its files, and the application removes empty directories.
- A library file never depends on the working copy after an import.

| Event | Result |
|---|---|
| The client is not reachable during an add | The request fails. No row exists. |
| The database write fails after an add | The service removes the new job from the client. |
| The link step fails | The service removes its links, and the job and the row when it created both. |
| The client is not reachable during a status read | The list and the detector keep the last known status. A route for one download returns 500 and keeps the row. With Transmission, the client reports `error`, and the download can get the status `error`. |
| The application restarts during the post-add verifier | The detector runs the completion gate when it finds the download finished. |
| The application restarts during a native download | Resume data continues the transfer. At most 5 minutes of state are lost. |
| A task is interrupted | DBOS runs it again from the start. |
| The search client disconnects | The search task is cancelled. Indexer requests that already run continue until their time limit, and their results are dropped. The saved results stay. |
| The `.torrent` URL is not reachable during the add | The add fails. |
| The add or the refresh of a torrent uses an unsafe title in a path | The API returns 422 with a fixed text. |

## Security

- Every route needs a signed-in user. A regular user can read the list, the count, and one download. The other routes need a superuser.
- An API token can use only the routes for a download and for an unblock. It needs the scope `downloads:write`. See [Auth](auth.md).
- The fetch of a `.torrent` file (`miramedia/torrents/fetch.py`) accepts only `http` and `https` without user information. The code rejects a host that resolves to a private, site-local, or loopback address, and it connects only to the address that it checked. The code checks each redirect again, follows at most 5, and reads at most 32 MiB. See [Security](../security.md).
- `_redact_torrent_url` in `miramedia/torrents/fetch.py` keeps only the scheme, the host, and the port of a download URL for a log message. The search response has no download URL.
- A title from an indexer is untrusted. `miramedia/torrents/paths.py` turns it into one path component before any file operation.
- The manual map resolves each path and rejects a path outside the torrent directory.
- The media probe in `miramedia/torrents/mediainfo.py` gives each path to ffprobe with the prefix `file:`.
- The clients keep their passwords and keys in the configuration.

## Tests

| Topic | Files |
|---|---|
| Clients and manager | `tests/test_download_client_status_mapping.py`, `tests/test_download_manager_lifecycle.py`, `tests/test_native_bulk_torrent_status.py`, `tests/test_native_resume_reconciliation.py`, `tests/test_qbittorrent_category.py`, `tests/test_transmission_download.py`, `tests/test_sabnzbd_backend.py`, `tests/test_sabnzbd_client.py`, `tests/test_sabnzbd_job_identity.py`, `tests/test_sabnzbd_identity_migration.py`, `tests/test_get_torrent_files_contract.py` |
| Download flow and routes | `tests/test_torrent_router_orchestration.py`, `tests/test_reused_download_cleanup.py`, `tests/test_try_download_first_valid.py`, `tests/test_torrent_delete_commits.py`, `tests/test_torrent_cursor_validation.py`, `tests/test_torrent_live_status_session.py`, `tests/test_bulk_torrent_batch_lookups.py`, `tests/test_detail_torrents_batched_enrichment.py`, `tests/test_custom_torrent_search.py` |
| Manual add | `tests/test_manual_parse_route.py`, `tests/test_import_candidate_matching.py` |
| Diagnose | `tests/test_acquisition_explanation.py`, `tests/test_acquisition_explanation_contract.py` |
| Automatic download and upgrades | `tests/test_auto_download.py`, `tests/test_auto_download_id_impl.py`, `tests/test_auto_download_overlap_guard.py`, `tests/test_auto_download_sweep_candidates.py`, `tests/test_movie_quality_upgrades.py` |
| Screening and blocks | `tests/test_malware_release_screening.py`, `tests/test_torrent_inspection_meaningful_video.py`, `tests/test_torrent_suspicious_payload_files.py`, `tests/test_torrent_post_add_verifier.py`, `tests/test_torrent_completion_gate.py`, `tests/test_torrent_screened_notice.py`, `tests/test_block_and_remove.py`, `tests/test_source_torrent_blocking.py`, `tests/test_torrent_blocks_api.py`, `tests/test_torrent_block_normalize.py`, `tests/test_torrent_denylist_batch.py`, `tests/integration/test_torrent_block_repository.py` |
| Paths and fetch | `tests/test_torrent_filepath.py`, `tests/test_torrent_path_containment.py`, `tests/test_torrent_paths_sanitize.py`, `tests/test_torrent_dir_cleanup.py`, `tests/test_torrent_source_files.py`, `tests/test_torrent_payload_fetch.py`, `tests/test_torrent_url_redaction.py`, `tests/test_torrent_parsing_bencode.py` |
| Detector and retry rules | `tests/test_scheduler_torrents.py`, `tests/test_import_backoff.py` |
| Integrity and probing | `tests/test_integrity_audit_task.py`, `tests/test_integrity_compare_and_set.py`, `tests/test_integrity_mismatch_api.py`, `tests/test_integrity_pagination_sql.py`, `tests/test_integrity_path_resolve.py`, `tests/test_integrity_repository_lookups.py`, `tests/test_mediainfo.py`, `tests/test_quality_naming.py` |
| Frontend | `web/src/components/torrents/add-torrent-dialog.test.tsx`, `web/src/components/acquisition/acquisition-explanation.test.tsx` |

Gaps in the tests:

- No test runs against a real qBittorrent, Transmission, or SABnzbd server.
- The search and download dialog has no test file of its own.
- `tests/integration/test_torrent_block_repository.py` marks the unblock of an upper case row as an expected failure.

## Known gaps

This list comes from a reading of the code. The defects were not reproduced in a running application.

### Conflicts between the docs and the code

- The guide `web/content/docs/configuration/download-clients.mdx` says to enable at most one torrent client. The code accepts several and uses the first one in the fixed order.
- The comment in `config.example.toml` for `continuous_download` mentions upgrades. An upgrade also needs `quality_upgrades`.
- The quality `sd` has the text `400p` in `miramedia/torrents/schemas.py` and the label `480p` in `miramedia/torrents/quality_naming.py`.
- The screening notification names "Diagnostics" and "Blocked Releases". The page is now System, Status.

### Defects in the status

- The detector does not read rows with the status `error`. A download that recovers stays in `error` until a later status refresh. One failed status call to Transmission during a refresh, or directly after the add, is enough to save `error`.
- The native client almost never reports `error`. `_status_from_handle` in `miramedia/torrents/backends/native.py` checks the error code only after all normal states. A download that stops on a disk error stays at `downloading`.
- A finished Transmission torrent that is stopped before the detector reads it maps to `unknown`. The detector does not see it as finished while it is stopped. The mapping is in `miramedia/torrents/backends/transmission.py`.
- The retry route on a paused torrent resumes the job but keeps the status `paused`, because a refresh keeps that status.
- When the native client can never move the data, the torrent stays at `downloading` with 100 percent. The user gets no message.

### Defects in the download flow

- The address check in `miramedia/torrents/fetch.py` blocks private addresses. Preflight then cannot read a `.torrent` URL that a local Prowlarr or Jackett serves. The add fails too. Each torrent client calls `get_torrent_hash` in `miramedia/torrents/inspection.py`, which uses the same check and raises `ValueError`. The API returns 500, and an automatic download ends its attempt. Magnet links are not affected.
- A `.torrent` URL that redirects to a magnet link fails. `_guarded_fetch_torrent_bytes` in `miramedia/torrents/fetch.py` raises an error, and `get_torrent_hash` does not use the magnet link.
- A wrong library name in a manual download uses up the token.
- When the pause after an add fails, the service does not remove the job or the row. `download_and_link` in `miramedia/torrents/service.py` calls the pause outside the block that starts the cleanup. The row stays without a link until the next start of the application, and the job stays in the client.
- The search stream sends a chunk also when it cannot save it. A download of such a result returns 500, because `get_result` in `miramedia/indexers/repository.py` does not handle a missing row. The chunk code is `stream` in `miramedia/torrents/search_stream.py`.
- `quality_override` in the body of `POST /api/v1/torrents/{torrent_id}/map` has no effect. The function is `map_torrent_files` in `miramedia/torrents/route_orchestration.py`.
- The same function stores the SABnzbd job ID as `source_info_hash` for a Usenet job. The download flow stores null.

### Defects in automatic download

- When `[misc] cleanup_after_import` is false, the file row of a movie keeps its torrent. The movie then never gets an upgrade, because the check does not look at the import status. The function is `_auto_download_for_movie_impl` in `miramedia/media_service.py`.
- An episode with a file row is never searched again, also when its import failed or its file is gone.
- An error other than a rejected release stops the attempt for a movie. The next release in the list is not tried.
- After the approval of a movie request, a null value of continuous download on the movie does not use the global default. The search starts also when `[misc] continuous_download` is false. The same search for a show checks the global default. The function is `_auto_download_for_movie_impl` in `miramedia/media_service.py`.

### Defects in delete, blocks, and clients

- The native client is a process singleton, and a manager reset does not build it again. A change of its port or rate limits needs a restart of the application.
- A delete with `block_hash=true` on a Usenet job stores the job ID in `torrent_block`. The unblock route rejects an ID that is not hexadecimal with 40 or 64 characters.
- An unblock compares only with lower case. An old row in upper case cannot be removed. The function is `remove_blocked_hash` in `miramedia/torrents/repository.py`.
- The delete route ignores a `RuntimeError` from a client. The row then goes away while the job can still run. Another error, for example a refused delete of SABnzbd or a connection error, returns 500 and keeps the row.
- The code default `localhost` for the SABnzbd host fails its own check, because it has no scheme.
- The cleanup of a download without a media link in `miramedia/torrents/service.py` drops the row also when the client refuses the delete. The job then stays in the client without a row.
- The daily cleanup of empty directories does not protect a known torrent when the path of a torrent root contains a symbolic link. `prune_empty_dirs_under_roots` in `miramedia/torrents/paths.py` compares a path that is not resolved with a resolved path. The task can then remove the empty directory of a known torrent after 24 hours.
- Each torrent client can leave the file `<title>.torrent` in the completed root. Only the native client removes it.
- The startup cleanup of rows without links does not remove the job from the client.
- `torrent.screened` has no listener in `web/src/`. The dashboard shows no message. The screening notification also does not go to the in-app list, because `_announce_screened` in `miramedia/torrents/screening.py` calls the manager for external providers directly.
- `check_connections` in `miramedia/torrents/manager.py` has no caller.

### Limits

- MiraMedia uses one torrent client at a time.
- The API has no search, sort, or status filter for the list.
- A paused SABnzbd job shows as downloading.
- Not verified: torrents that have only a version 2 info-hash.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-DL-01 | Controls for quality upgrades. Add a global switch and a cutoff in Settings. Add an API and a control for the two fields on a movie. Today an operator edits `config.toml`, and the fields on a movie have no write path. | Planned | Design 309 and plan 469 (local plans) |
| FUT-DL-02 | Quality upgrades for shows. An episode can get a better resolution. The old file stays. The feature is opt-in, with the same ladder and cutoff rules as movies. | Planned | Design 309 and plan 473 (local plans) |
| FUT-DL-03 | A codec and HDR ladder for upgrades, in addition to resolution. | Candidate | Design 309 (local plan) |
| FUT-DL-04 | Clear Usenet behavior without a client. The API returns 409 with a clear message when SABnzbd is off. A capability signal turns off the Download button. Automatic download skips Usenet results. | Planned | Design 319 (local plan) |
| FUT-DL-05 | Upload of an `.nzb` file of up to 5 MiB in the manual add. The file goes to SABnzbd. | Planned | Design 319 and plan 361 (local plans) |
| FUT-DL-06 | Blocks for Usenet releases. | Candidate | Design 319 (local plan) |
| FUT-DL-07 | An override for the executable title check. A superuser confirms it for one download. The request has a field `allow_flagged_title`. Without it, the API returns 422 with the code `executable_title_flagged`. The log records each override. The content checks still apply. Automatic download never uses it. | Candidate | Design 536 (local plan) |
| FUT-DL-08 | Detection of a native move that always fails. The client reads the failure alert of libtorrent, or counts 5 failed attempts. The torrent gets the status `error`, and the user gets one notification and a way to try again. | Candidate | Design 541 (local plan) |
| FUT-DL-09 | Replay of one chosen release in Diagnose. The same evaluator explains it. The replay never downloads. | Candidate | Design 577 (local plan) |
| FUT-DL-10 | Search, sort, and a status filter in the list API, with a matching total. The browser then does not load all rows. | Candidate | Plan 282 (local plan) |
| FUT-DL-11 | A message in the dashboard when screening removes a download. The event `torrent.screened` exists already. | Candidate | Plan 537 (local plan) |
| FUT-DL-12 | File selection in the client. The client downloads only the necessary files of a release. | Candidate | Plan 534 (local plan) |
| FUT-DL-13 | A request header for the SABnzbd key. This needs SABnzbd 3 or later. | Candidate | Plan 281 (local plan) |
| FUT-DL-14 | A rule for the file states that allow a new automatic download of an episode, for example a failed import or a missing file. | Candidate | Plan 507 (local plan) |
| FUT-DL-15 | Move the change to `finished` into one service function. | Proposal | The code of `miramedia/torrents/service.py` |

Open questions:

- Can a season pack upgrade a season in which some episodes are already better?
- Can an upgrade ever delete the poorer file? The owner policy today keeps all files.
- Which stable key identifies a Usenet release for a block?
- Can an API token with `downloads:write` use the title override?
- Does the native move check use the libtorrent alert or an attempt count?
