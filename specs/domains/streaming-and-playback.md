# Streaming and playback

| | |
|---|---|
| Status | Shipped. Streaming, downloads, and Continue Watching are on by default. |
| Code | `miramedia/streams/`, `miramedia/playback/`, `web/src/lib/mediabunny.ts`, `web/src/lib/video-player-subtitles.ts`, `web/src/components/video-player-dialog.tsx`, `web/src/hooks/use-playback-progress.ts`, `web/src/hooks/use-watched-state.ts` |
| API prefix | `/api/v1/streams`, `/api/v1/playback` |
| Baseline | Version 1.2.0 |

## Purpose

This domain plays and downloads imported movie and episode files in the browser. The server sends the original file, or an HLS copy that ffmpeg makes. The browser can also remux the original file when it cannot play the file directly.

The domain also stores what each user watched. It saves a resume position for each file and a watched state for each movie and episode. The dashboard row **Continue Watching** and the **Watch Next** page read this data.

## Scope and ownership

This domain owns:

- Range playback and direct download of imported files.
- The HLS probe, the HLS encode process, the HLS cache, and `cleanup_hls_cache_task`.
- Delivery of subtitle files to the player.
- The tables `playback_progress` and `media_watch_state`.
- The Continue Watching and Watch Next queries.
- The browser player.

This domain does not own:

- Import of files, and the `file_status` of a file. See [imports](imports.md).
- The movie and episode records, file names, and the `media_file_inventory` table. See [library](library.md) and [data model](../data-model.md).
- Search and download of subtitles. See [subtitles](subtitles.md).
- Permanent encodes that replace library files. See [encode](encode.md).
- Custom lists, the `[watchlists]` keys, and the Watch Next page. See [watchlists](watchlists.md).
- Library expiry. The prune domain reads `media_watch_state` directly to select candidates. See [prune](prune.md).
- The Jellyfin dry run. It reads playback state and never writes it. See [viewing sync](viewing-sync.md).

## Concepts

| Term | Meaning |
|---|---|
| Original file | The imported video file on disk. |
| File ID | The UUID of a `movie_file` or `episode_file` row. Every stream route requires it as the `file_id` query parameter. |
| Direct play | The browser plays the original file in a native `<video>` element. The server decides direct play from the file extension only. |
| Probe | A request that tells the player whether to use direct play or HLS. |
| HLS copy | A playlist with MPEG-TS segments, H.264 video, and AAC audio. ffmpeg makes it from the original file. |
| Published HLS copy | An HLS copy in its final cache directory, with a `.complete` marker. |
| Warm | A background HLS encode that a probe starts. |
| Browser remux | The browser reads the file with Mediabunny and feeds fragmented MP4 to Media Source Extensions. It copies the video packets. It decodes the audio and encodes it to AAC. |
| Progress | The saved position of one user in one file. |
| Completed | A flag on progress. It is true when the position is at or after the completion threshold. |
| Watched state | The watched flag of one user for one movie or episode. |
| Derived state | A watched state that comes from completed progress. |
| Manual state | A watched state that the user set by hand. It wins over a derived state. |
| Continue Watching | The list of files that have incomplete progress. |
| Watch Next | The next unwatched, imported episode of each show that the user started. |

## Data model

The stream routes have no table of their own. They read and write `media_file_inventory` through `miramedia/media_inventory.py` to skip directory scans.

### `playback_progress`

One row for each user and file. Defined in `miramedia/playback/models.py` (`PlaybackProgress`).

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row ID | Primary key |
| `user_id` | UUID | Owner | Not null. References `user.id`, delete cascades |
| `movie_file_id` | UUID | Movie file | Nullable. References `movie_file.id`, delete cascades |
| `episode_file_id` | UUID | Episode file | Nullable. References `episode_file.id`, delete cascades |
| `position_ms` | integer | Saved position | Not null |
| `duration_ms` | integer | File duration that the client sent | Not null |
| `completed` | boolean | Completion flag of the last write | Not null, default false |
| `updated_at` | timestamp with time zone | Time of the last write | Not null, default now |

Table rules:

- The check `playback_progress_file_xor` requires exactly one of `movie_file_id` and `episode_file_id`.
- The partial unique indexes `uq_playback_progress_user_movie_file` and `uq_playback_progress_user_episode_file` allow one row for each user and file.
- The index `ix_playback_progress_user_updated_at` supports the Continue Watching order.

| `completed` | Meaning | Allowed next state | Changed by |
|---|---|---|---|
| false | The file is in progress | true, or row deleted | A progress write at or after the threshold |
| true | The file was played to the end | false, or row deleted | A progress write before the threshold |

### `media_watch_state`

One row for each user and movie or episode. Defined in `miramedia/playback/models.py` (`MediaWatchState`). There is no row for a show or a season.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row ID | Primary key |
| `user_id` | UUID | Owner | Not null. References `user.id`, delete cascades |
| `movie_id` | UUID | Movie | Nullable. References `movie.id`, delete cascades |
| `episode_id` | UUID | Episode | Nullable. References `episode.id`, delete cascades |
| `watched` | boolean | Watched flag | Not null |
| `play_count` | integer | Number of completed plays | Not null, default 0 |
| `source` | string(10) | `derived` or `manual` | Not null. Check `media_watch_state_source_valid` |
| `watched_at` | timestamp with time zone | Time of the last watched change | Nullable |
| `updated_at` | timestamp with time zone | Time of the last write | Not null, default now |

Table rules:

- The check `media_watch_state_media_xor` requires exactly one of `movie_id` and `episode_id`.
- The partial unique indexes `uq_media_watch_state_user_movie` and `uq_media_watch_state_user_episode` allow one row for each user and title.

| State (`source`, `watched`) | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| No row | The user has no watched state for the title | Derived watched, manual watched, manual unwatched | A completed progress write, or a manual action |
| `derived`, true | Completed progress exists, or existed when the row was last written | Derived unwatched, manual watched, manual unwatched, no row | Progress writes and deletes, or a manual action |
| `derived`, false | Progress was reset or is incomplete. The play count stays. | Derived watched, manual watched, manual unwatched, no row | The same |
| `manual`, true | The user marked the title as watched | Manual unwatched, derived watched, derived unwatched, no row | A manual action, or a clear of the override |
| `manual`, false | The user marked the title as unwatched | Manual watched, derived watched, derived unwatched, no row | The same |

"No row" is reached again only when the user clears all viewing activity, or when the title or the user is deleted.

### HLS cache on disk

The cache root is `MIRAMEDIA_HLS_CACHE`, default `/app/images/hls`. Defined in `miramedia/streams/transcode.py`.

| Entry | Meaning |
|---|---|
| `<key>/` | The published HLS copy. The key is the first 32 hexadecimal characters of a SHA-256 hash of the cache version, the resolved path, the modification time, and the size. |
| `.tmp-<key>-<8 hex>/` | The working directory of one encode. |
| `index.m3u8` | The playlist. |
| `seg_%03d.ts` | The segments. The target length is 4 seconds. |
| `.complete` | The marker of a finished encode. |
| `.lastread` | The time of the last segment read. |

| State of an HLS copy | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| Absent | No directory exists for the key | Encoding | A probe or a playlist request |
| Encoding | A temporary directory and an ffmpeg process exist | Published, absent | ffmpeg exit, cancellation, or shutdown |
| Published | The final directory has `.complete` | Absent | The cache sweep |

## Behavior

### Authorize a stream request

There are no stream tokens and no signed URLs. The browser sends the session cookie with each media request.

1. The router requires an active and verified user.
2. The feature gate reads `[streams]`.
3. The service loads the file row and compares its owner with the ID in the path.
4. The service resolves the path on disk and checks that it is inside a library root.
5. The router releases the database session before it sends bytes or waits for ffmpeg.

| ID | Requirement |
|---|---|
| REQ-PLAY-001 | Every route under `/api/v1/streams` must require an active, verified user (`current_active_user`). |
| REQ-PLAY-002 | Every route under `/api/v1/streams` must reject a personal API token with status 403, because no stream route declares a token scope. |
| REQ-PLAY-003 | Every stream route must require the `file_id` query parameter. |
| REQ-PLAY-004 | The service must return 404 when the file does not exist, and when the file belongs to a different movie or episode than the path names. |
| REQ-PLAY-005 | The service must return 404 when the resolved path is outside the configured library roots for that media type. |
| REQ-PLAY-006 | The service must apply the library root check to a path from `media_file_inventory` and to a path from a directory scan. |
| REQ-PLAY-007 | The allowed roots must be `[misc]` `movie_directory` and `movie_libraries` for movies, and `show_directory` and `show_libraries` for episodes. |
| REQ-PLAY-008 | The service must release the database session before it sends a file, a segment, or a subtitle, and before it waits for an HLS encode. |
| REQ-PLAY-009 | A user who passes the authentication check can stream every file in the library. |

### Resolve the file on disk

1. The service looks for a `media_file_inventory` row with the file ID and the kind `video`.
2. If the row exists and the path exists on disk, the service uses that path. If the path is gone, it deletes the row and continues.
3. The service builds the candidate file name stems from the current naming rules.
4. For each stem, it looks for an exact name with a known extension. Then it looks for a file whose name starts with the stem. The second comparison ignores case.
5. It writes the found path to the inventory.

| ID | Requirement |
|---|---|
| REQ-PLAY-010 | The service must accept these video extensions: `.mp4`, `.mkv`, `.avi`, `.webm`, `.mov`, `.m4v`, `.ts`, `.wmv`. |
| REQ-PLAY-011 | A video route must return 404 with "Video file not found on disk" when the inventory has no path that exists and no candidate file exists. An existing inventory path must be used also when its name does not match a candidate name. |
| REQ-PLAY-012 | The service must write a newly found path to the inventory one time. On an inventory hit, it must not write the path again. It must update only the recorded size, modification time, and last seen time, and only when the size or the modification time changed. |

### Stream or download the original file

`/api/v1/streams/movies/{movie_id}` and `/api/v1/streams/episodes/{episode_id}` send the original file. The router returns a Starlette `FileResponse`, which handles HTTP ranges.

| ID | Requirement |
|---|---|
| REQ-PLAY-020 | A request without a `Range` header must return 200 with the full file and `Accept-Ranges: bytes`. |
| REQ-PLAY-021 | A request with one satisfiable range must return 206 with `Content-Range`. |
| REQ-PLAY-022 | A range outside the file must return 416, and a malformed range header must return 400. |
| REQ-PLAY-023 | The response must carry `ETag` and `Last-Modified`, and must honor `If-Range`. |
| REQ-PLAY-024 | The response for a video file must carry `Cache-Control: private, max-age=3600`. |
| REQ-PLAY-025 | The content type must come from the file name, with `application/octet-stream` when the type is unknown. A response with two or more separate ranges must use `multipart/byteranges`, with the file type in each part. |
| REQ-PLAY-026 | With `download=true`, the response must carry `Content-Disposition: attachment` with the file name. A name with quotes, line breaks, or characters outside Latin-1 must work. The header then has the encoded UTF-8 form. |
| REQ-PLAY-027 | With `download=true`, the route must require `[streams] downloads` and must not require `[streams] enabled`. |
| REQ-PLAY-028 | Without `download=true`, the route must require `[streams] enabled` and must not require `[streams] downloads`. |
| REQ-PLAY-029 | A disabled feature must return 503 with "Streaming feature is disabled" or "Downloads feature is disabled". Exception: a subtitle route, which needs both switches off, returns 503 with "Streaming and downloads features are disabled". |

The web app downloads a file with a plain link. The browser handles the transfer. The app does not read the file into memory.

### Probe a file

The player calls a probe route before playback.

| ID | Requirement |
|---|---|
| REQ-PLAY-030 | The probe must return `direct_play`, `container`, and `hls_playlist_url`. |
| REQ-PLAY-031 | The probe must report `direct_play` as true for `.mp4`, `.m4v`, `.webm`, and `.mov`, and false for every other extension. |
| REQ-PLAY-032 | The probe must return no `hls_playlist_url` when `direct_play` is true, also when an HLS copy exists. |
| REQ-PLAY-033 | The probe must return no `hls_playlist_url` when ffmpeg is not on the `PATH`. |
| REQ-PLAY-034 | When `direct_play` is false, ffmpeg is on the `PATH`, and the HLS copy is not published, the probe must start a warm and must return no `hls_playlist_url`. |
| REQ-PLAY-035 | The probe must return an `hls_playlist_url` only for a published HLS copy. |
| REQ-PLAY-036 | A failed warm must be logged and must not change the probe response. |

The first play of an MKV file therefore uses the original file and starts an encode. A later play can use the HLS copy.

### Serve an HLS copy

| ID | Requirement |
|---|---|
| REQ-PLAY-040 | When no published copy exists, the playlist route must start an encode or join the encode that runs, and must return as soon as the playlist and one segment exist. |
| REQ-PLAY-041 | The playlist route must add `file_id` to every segment URI and to every `URI` attribute in the playlist. |
| REQ-PLAY-042 | When no published copy exists, the playlist route must return 503 when ffmpeg is missing, when ffmpeg fails before the first segment, and when a new request arrives during HLS shutdown. A published copy must be served without ffmpeg. |
| REQ-PLAY-043 | The playlist response must carry `Cache-Control: no-store` until the copy is published, and `private, max-age=3600` after that. |
| REQ-PLAY-044 | The playlist content type must be `application/vnd.apple.mpegurl`, and the segment content type must be `video/mp2t`. |
| REQ-PLAY-045 | The segment route must look in the current HLS directory first, and then in the published directory. This order covers a publish between two requests. |
| REQ-PLAY-046 | The segment route must serve only a name that ffmpeg writes: `seg_`, three or more digits, and `.ts`. Other names must return 404. The route must also reject a path that resolves outside the HLS directory with status 404. |
| REQ-PLAY-047 | The segment route must update `.lastread` at most one time in 60 seconds for each directory. A write error must not fail the request. |
| REQ-PLAY-172 | A segment response must carry `Cache-Control: private, no-store`. |

### Run an HLS encode

`ensure_hls_playlist` in `miramedia/streams/transcode.py` owns the encode. The command uses `libx264` with the preset `veryfast` and CRF 23, and `aac` at 128 kbit/s. The playlist type is `event`.

```mermaid
stateDiagram-v2
    [*] --> Spawning: request or warm
    Spawning --> WaitingForSegment: process started
    WaitingForSegment --> Encoding: playlist and first segment exist
    WaitingForSegment --> Failed: process exit or 120 s
    Encoding --> Published: exit code 0, marker, rename
    Encoding --> Failed: other exit code
    Spawning --> Cancelled: shutdown
    WaitingForSegment --> Cancelled: shutdown
    Encoding --> Cancelled: shutdown
    Failed --> [*]: temporary directory removed
    Cancelled --> [*]: process reaped, directory removed
    Published --> [*]
```

| ID | Requirement |
|---|---|
| REQ-PLAY-050 | Requests in one process for the same cache key must share one encode. |
| REQ-PLAY-051 | A cancelled request, for example after a client disconnect, must not stop the shared encode. |
| REQ-PLAY-052 | An encode must write to its own temporary directory and must publish with a directory rename after ffmpeg exits with code 0. |
| REQ-PLAY-053 | The service must write `.complete` only after exit code 0. |
| REQ-PLAY-054 | When a published copy already exists at publish time, the service must delete the temporary directory and keep the published copy. |
| REQ-PLAY-055 | The service must stop ffmpeg and fail the encode when the first segment does not exist after 120 seconds. |
| REQ-PLAY-056 | To stop ffmpeg, the service must send terminate, wait up to 5 seconds, then send kill, and must wait for the process exit. |
| REQ-PLAY-057 | A failed encode must remove its temporary directory, except when ffmpeg cannot start or the publish rename fails. The log of an ffmpeg failure after the first segment must hold at most the last 2000 characters of the ffmpeg error output. A failure before the first segment logs no ffmpeg output. |
| REQ-PLAY-058 | A cancelled encode must not publish, also when ffmpeg exits with code 0. |
| REQ-PLAY-059 | An encode that is cancelled after ffmpeg started must reap the child process, finish the read of the error output, and then remove the temporary directory. A cancellation before the process start, or a process start that fails during the cancellation, can leave the temporary directory. See REQ-PLAY-062. |
| REQ-PLAY-174 | The service must give the source to ffmpeg with the prefix `file:`, so that ffmpeg reads a name with a colon as a file name and not as a protocol. |
| REQ-PLAY-060 | A cancellation during the process start must wait for the start, and then stop the new process. |
| REQ-PLAY-061 | Application shutdown must cancel and settle every encode, warm, and readiness task (`shutdown_hls_transcode`). |
| REQ-PLAY-062 | The start of an encode must remove temporary directories that have no write in the last hour. |
| REQ-PLAY-063 | A change of the resolved source path, size, or modification time must give a new cache key. Two paths that resolve to the same file have the same key. |
| REQ-PLAY-175 | When `[streams] max_transcodes` encodes run in the process, a request for another file must not start an encode. The playlist route must answer 503 with a message, and the probe must return `transcode_busy` as true. A value of 0 means no limit. |

Two processes can encode the same file at the same time. Each process uses its own temporary directory. The second publish has no effect on playback.

### Clean the HLS cache

`cleanup_hls_cache_task` calls `sweep_hls_cache`. The sweep reads the directories in the cache root and skips names that are not cache entries.

1. The sweep never deletes an encode that runs in its own process.
2. It treats a directory as recent when its activity time (REQ-PLAY-073) is in the last hour. A write time counts only when no file access time exists.
3. It deletes directories that are older than the age limit, and incomplete directories without a write in the last hour. Recent directories are exempt.
4. If the cache is still over the size limit, it deletes complete directories that are not recent, oldest first.
5. If the cache is still over the size limit, it deletes recent directories, least recently used first. A directory with activity in the last 5 minutes stays.
6. If the cache is still over the size limit, it logs a warning.

| ID | Requirement |
|---|---|
| REQ-PLAY-070 | The sweep must not run when `hls_cache_max_gb` or `hls_cache_max_age_days` is zero or negative. |
| REQ-PLAY-071 | The sweep must never delete a directory of an encode that runs in the same process. |
| REQ-PLAY-072 | The sweep must never delete a directory with activity (REQ-PLAY-073) in the last 300 seconds. The sweep measures activity one time, before it deletes. A read after that measurement does not protect the directory. |
| REQ-PLAY-073 | The sweep must measure activity as the latest of the `.lastread` time and the newest file access time. When no file access time exists, the newest write time must replace it. |
| REQ-PLAY-074 | The sweep must delete an incomplete directory when its newest write is at least 1 hour old and no read made it recent. |
| REQ-PLAY-075 | The sweep must run in a worker thread and must return the counts of deleted directories, freed bytes, remaining bytes, and recent directories. The count of recent directories includes those that step 5 deletes. The byte counts assume that each deletion succeeds. The task must log the first three values. |

### Deliver a subtitle to the player

`/api/v1/streams/subtitles/movies/{movie_id}/{language}` and `/api/v1/streams/subtitles/episodes/{episode_id}/{language}` send a subtitle file that is next to the video. The file name is the video stem, the language code, and the extension.

| ID | Requirement |
|---|---|
| REQ-PLAY-080 | A subtitle route must work when `[streams] enabled` or `[streams] downloads` is true, and must return 503 when both are false. |
| REQ-PLAY-081 | The `language` must match two or three letters with an optional region of two to four letters. Other values must return 422. |
| REQ-PLAY-082 | The service must accept these subtitle extensions: `.srt`, `.vtt`, `.ass`, `.ssa`, `.sub`. |
| REQ-PLAY-083 | The service must convert `.srt` to WebVTT and must send other formats without a change. |
| REQ-PLAY-084 | The service must return 413 when an `.srt` file is larger than 5 MiB. |
| REQ-PLAY-085 | The service must cache at most 512 converted files in memory for at most 1 hour. A file with a new path, size, or modification time must not use the old entry. A change that keeps all three values is not detected. |
| REQ-PLAY-086 | The service must apply the library root check to the subtitle path. |
| REQ-PLAY-173 | A subtitle response must carry `Cache-Control: private, no-store`. |

See [subtitles](subtitles.md) for how the files get to disk.

### Play in the browser

`VideoPlayerDialog` runs the steps. The order is in `runPlaybackLoad` in `web/src/lib/video-player-subtitles.ts`.

1. The dialog starts all subtitle requests. Playback does not wait for them.
2. The dialog calls the probe.
3. If the probe returns an HLS URL and the browser plays HLS natively, the `<video>` element plays the playlist.
4. If the probe returns an HLS URL and the browser cannot play HLS natively, the dialog plays the playlist through the browser remux.
5. If there is no HLS URL, the probe failed, or the start of the remux in step 4 failed, the `<video>` element plays the original file with range requests. Exception: when step 4 finds no WebCodecs or Media Source Extensions, the dialog shows an error and does not try the original file.
6. If the `<video>` element reports an error for the original file or the HLS playlist, the dialog starts the browser remux of the original file. It tries this one time.
7. If the browser remux fails, the dialog shows an error and a **Download File** button.

The browser remux works as follows:

- It needs `VideoDecoder`, `AudioDecoder`, and either `MediaSource` or `ManagedMediaSource`.
- It reads MP4, Matroska, WebM, MPEG-TS, QuickTime, and HLS input. It uses range requests with the session cookie.
- It copies the video packets of the first video track. It does not encode video again.
- It decodes the first audio track and encodes it to AAC. A bundled decoder adds AC-3 support.
- A seek outside the buffered range restarts the remux at the keyframe at or before the target. The player waits 250 ms after the last seek event.

| ID | Requirement |
|---|---|
| REQ-PLAY-090 | The player must not wait for subtitles before it starts playback. |
| REQ-PLAY-091 | A failed subtitle request must not affect the other subtitles or the playback. |
| REQ-PLAY-092 | The player must prefer a published HLS copy to the original file when the probe returns its URL. The probe returns no URL for a direct play file (REQ-PLAY-032). |
| REQ-PLAY-093 | A failed probe must fall through to the original file. |
| REQ-PLAY-094 | The player must try the fallback to the browser remux one time for each load. |
| REQ-PLAY-095 | The player must show "This browser cannot play this file." when it needs the browser remux and WebCodecs or Media Source Extensions are missing, and when the `<video>` element reports an error after the fallback. Direct play and native HLS need neither API. |
| REQ-PLAY-096 | The player must show a **Download File** button on an error only when `downloads` is true. |
| REQ-PLAY-097 | The browser remux must wait at most 30 seconds for the media pipeline to open. |
| REQ-PLAY-098 | The browser remux must keep a chunk that failed to append, must retry it, and must stop with an error after 3 failures in a row. A full buffer must not count as a failure. Exception: when the removal of old data throws an error, the remux drops the chunk. |
| REQ-PLAY-099 | When the buffer is full, the browser remux must remove data that is more than 30 seconds behind the current position. |
| REQ-PLAY-100 | Closing the dialog must abort the probe and subtitle requests, dispose the remux, and revoke every object URL. It must not abort the last progress request. |

### iOS behavior

| ID | Requirement |
|---|---|
| REQ-PLAY-101 | The browser remux must use `ManagedMediaSource` when it exists, and `MediaSource` otherwise. iPhone Safari has only `ManagedMediaSource`. |
| REQ-PLAY-102 | With `ManagedMediaSource`, the player must set `disableRemotePlayback` before it sets the video source. |
| REQ-PLAY-103 | With `ManagedMediaSource`, the player must append data only between the `startstreaming` and `endstreaming` events. |
| REQ-PLAY-104 | The `<video>` element must set `playsInline`, so that iPhone does not force full screen. |

Safari also plays a published HLS copy natively. Below the `lg` breakpoint, the player dialog fills the screen and respects the bottom safe area.

### Save progress

The player sends the position while the video plays. The hook `use-playback-progress` controls the rate.

1. The first sample is sent at once. After that, the hook sends at most one timed sample every 10 seconds. An immediate send (step 2) ends this window, so the next sample is sent at once.
2. A pause, a finished seek, the end of the video, and the close of the dialog send the pending sample at once.
3. The hook sends one request at a time. It keeps only the newest waiting sample, but it never replaces a waiting end sample with a normal sample.
4. The service computes the completed flag and applies the write rules.

The completion threshold is the larger of 90 percent of the duration and the duration minus 30 seconds. For a file longer than 5 minutes, the title completes 30 seconds before the end. For a shorter file, it completes at 90 percent.

| ID | Requirement |
|---|---|
| REQ-PLAY-110 | `duration_ms` must be from 1,000 to 86,400,000. `position_ms` must be 0 or more and at most `duration_ms` plus 1,000. Other values must return 422. |
| REQ-PLAY-111 | A write for an unknown file, or for a file of the other media kind, must return 404. |
| REQ-PLAY-112 | In each progress write that it accepts, the service must set `completed` to true when the position is at or after the completion threshold, and to false otherwise. An ignored write (REQ-PLAY-113 and REQ-PLAY-114) must not change the stored flag. |
| REQ-PLAY-113 | The service must ignore a position below 5,000 ms that is not completed. It must return the existing progress or `null`. |
| REQ-PLAY-114 | The service must ignore a write when the last write is less than 5 seconds old, the position moved less than 2,000 ms, and `completed` did not change. |
| REQ-PLAY-115 | The service must write a change of `completed` also inside the 5 second window. REQ-PLAY-113 applies first, so a position below 5,000 ms that is not completed does not reset a completed file. |
| REQ-PLAY-116 | The last accepted write must win. An accepted lower position must replace a higher position. REQ-PLAY-113 and REQ-PLAY-114 decide which writes the service ignores. |
| REQ-PLAY-117 | A change to completed must add 1 to `play_count` one time, also when two requests arrive together. |
| REQ-PLAY-118 | A later write while the file stays completed must not add to `play_count`. |
| REQ-PLAY-119 | A file that goes back to incomplete and completes again must add 1 to `play_count` again. |
| REQ-PLAY-120 | A progress write must update the watched state in the same transaction. |
| REQ-PLAY-121 | The web client must send at most one timed progress request every 10 seconds, and must send whole milliseconds. A flush must end the current 10 second window, so the next sample is sent at once. |
| REQ-PLAY-189 | A client can send the time of the sample as `sampled_at`. The service must ignore a sample that is up to 2 minutes older than the saved sample, and must return the saved progress. It must limit a time in the future to the time of the server. Without `sampled_at`, or with a bigger difference, the last request wins. |
| REQ-PLAY-122 | After a failed request, the web client must keep the sample when no newer sample is pending, and must send it with the next timed request or flush. Exception: a newer sample that already waits in the send queue does not stop this, so the old sample can be sent after the newer one. |

### Resume

- The dialog reads the saved progress when it opens.
- If the progress is incomplete and is at 5 seconds or more, the dialog shows **Resume from** and **Start over**.
- A start from Continue Watching, Watch Next, or a watchlist seeks to the saved position and shows no prompt.
- **Start over** waits for the open request, deletes the progress, and seeks to 0. If the delete fails, the dialog shows a message and playback continues.

| ID | Requirement |
|---|---|
| REQ-PLAY-125 | A delete of missing progress must return 204. |
| REQ-PLAY-126 | A delete of progress must recompute the derived watched state from the other files of the same title. |
| REQ-PLAY-127 | A delete of all progress must clear every derived watched flag of the user, and must keep manual states and play counts. |

### Set and read the watched state

| ID | Requirement |
|---|---|
| REQ-PLAY-130 | A manual state must win over progress. A progress write must never change a manual watched flag. |
| REQ-PLAY-131 | Without a manual state, a title must be watched when the user has completed progress on at least one of its files, or when the stored derived state is watched. A title thus stays watched after its file is deleted. The API, the lists, Up Next, and [prune](prune.md) must use this one rule. |
| REQ-PLAY-132 | A title without a manual state, without completed progress, and without a watched derived state must return `watched` false and `source` null. |
| REQ-PLAY-133 | A manual watched action must set `play_count` to at least 1 and must not add to a higher count. |
| REQ-PLAY-134 | A manual unwatched action must clear `watched_at` and must keep the play count. It must keep the saved position, except when the request has `clear_progress_file_id`. |
| REQ-PLAY-135 | A clear of the override must change a manual row to a derived row, must set `watched` from completed progress, and must keep the play count. |
| REQ-PLAY-136 | A clear of the override without a manual row must succeed and change nothing. |
| REQ-PLAY-137 | A season or show action must write a manual state for each episode in one statement. |
| REQ-PLAY-138 | A season or show action must skip season 0 unless `include_specials` is true. |
| REQ-PLAY-139 | An unknown movie, episode, season, or show must return 404. |
| REQ-PLAY-140 | A manual watched action, and a progress write that changes a file to completed, must remove the title from the custom lists of the user. This applies only when `[watchlists] auto_remove_watched` is on and custom lists are enabled. See [watchlists](watchlists.md). |
| REQ-PLAY-141 | A show watched action must also remove the show itself from those lists, under the conditions of REQ-PLAY-140. |

### Continue Watching

The query returns every incomplete progress row of the user, newest first. The item is a file, not a title. The query does not read `media_watch_state`.

The menu of an item has **Mark watched** and **Mark unwatched**. Both actions remove the item. The client sends one `PUT /api/v1/playback/watched` request with `clear_progress_file_id`. This is the atomic action.

| ID | Requirement |
|---|---|
| REQ-PLAY-150 | The list must hold only incomplete progress of the current user, sorted by `updated_at` with the newest first. |
| REQ-PLAY-151 | The `limit` must be from 1 to 50, with the default 20. The dashboard asks for 12. |
| REQ-PLAY-152 | The route must return 503 when `[playback] continue_watching` is false. Progress writes must continue to work. |
| REQ-PLAY-153 | With `clear_progress_file_id`, the service must delete the progress and set the manual state in one transaction. For a watched action with `[watchlists] auto_remove_watched` on and custom lists enabled, the same transaction must remove the list items. |
| REQ-PLAY-154 | A failure or a cancellation in that transaction must roll back all its changes. |
| REQ-PLAY-155 | The service must return 404 when `clear_progress_file_id` does not belong to `media_id`. |
| REQ-PLAY-156 | The action must succeed when the file has no progress. |

### Watch Next

`/api/v1/playback/watch-next` returns at most one episode for each show. A show counts as started when the user has progress or a watched state on one of its episodes. Season 0 counts only when the list includes specials.

| ID | Requirement |
|---|---|
| REQ-PLAY-160 | The list must hold the first unwatched episode of each started show, in season and episode order, that has an imported file. |
| REQ-PLAY-161 | The list must pass over an episode without an imported file and an episode that is marked as skipped. |
| REQ-PLAY-162 | The list must leave out season 0 unless `include_specials` is true. Activity in season 0 then must not make a show started and must not change the sort order. Without the parameter, `[watchlists.native] watch_next_include_specials` applies. |
| REQ-PLAY-163 | When an episode has several files, the list must prefer a file with incomplete progress, then the newest import. |
| REQ-PLAY-164 | The list must sort shows by the latest activity of the user. |
| REQ-PLAY-165 | The `limit` must be from 1 to 200, with the default 20. |
| REQ-PLAY-166 | The route must return 503 when Watch Next is off in the `[watchlists]` configuration. |

### Clear viewing activity

| ID | Requirement |
|---|---|
| REQ-PLAY-170 | `DELETE /api/v1/playback/viewing-state` must delete all progress and all watched states of the current user in one transaction. |
| REQ-PLAY-171 | The action must not delete custom lists or their items. |

## API

"User" means an active, verified user with a browser session or a JWT. No route in this domain accepts a personal API token.

### Streams

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/streams/movies/{movie_id}` | user | Stream or download a movie file. Query: `file_id`, `download`. |
| GET | `/api/v1/streams/movies/{movie_id}/probe` | user | Choose direct play or HLS. Query: `file_id`. |
| GET | `/api/v1/streams/movies/{movie_id}/hls/index.m3u8` | user | HLS playlist. Query: `file_id`. |
| GET | `/api/v1/streams/movies/{movie_id}/hls/{segment_name}` | user | HLS segment. Query: `file_id`. |
| GET | `/api/v1/streams/episodes/{episode_id}` | user | Stream or download an episode file. Query: `file_id`, `download`. |
| GET | `/api/v1/streams/episodes/{episode_id}/probe` | user | Choose direct play or HLS. Query: `file_id`. |
| GET | `/api/v1/streams/episodes/{episode_id}/hls/index.m3u8` | user | HLS playlist. Query: `file_id`. |
| GET | `/api/v1/streams/episodes/{episode_id}/hls/{segment_name}` | user | HLS segment. Query: `file_id`. |
| GET | `/api/v1/streams/subtitles/movies/{movie_id}/{language}` | user | Subtitle file of a movie. Query: `file_id`. |
| GET | `/api/v1/streams/subtitles/episodes/{episode_id}/{language}` | user | Subtitle file of an episode. Query: `file_id`. |

### Playback

Every operation applies to the current user only.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/playback/progress` | user | Progress of one file, or `null`. Query: `file_id`, optional `media_kind`. |
| PUT | `/api/v1/playback/progress` | user | Save progress. |
| DELETE | `/api/v1/playback/progress` | user | Delete progress of one file. Query: `file_id`. |
| DELETE | `/api/v1/playback/progress/all` | user | Delete all progress. |
| GET | `/api/v1/playback/continue` | user, `require_continue_watching_enabled` | Continue Watching list. |
| GET | `/api/v1/playback/watch-next` | user, `require_watch_next_enabled` | Watch Next list. |
| GET | `/api/v1/playback/watched` | user | Watched state of one title. Query: `media_kind`, `media_id`. |
| PUT | `/api/v1/playback/watched` | user | Set a manual state, with an optional `clear_progress_file_id`. |
| DELETE | `/api/v1/playback/watched` | user | Clear the manual state. |
| PUT | `/api/v1/playback/watched/season` | user | Set all episodes of a season. |
| PUT | `/api/v1/playback/watched/show` | user | Set all episodes of a show. |
| DELETE | `/api/v1/playback/viewing-state` | user | Delete all progress and watched states. |

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `cleanup_hls_cache_task` | background | Daily at 03:30 (`30 3 * * *`) | Delete old and over-budget HLS copies | It reads the disk state on each run and deletes only what still matches. A deleted copy is made again on demand. |

HLS encodes are not DBOS tasks. They are asyncio tasks in the API process. An encode that a crash interrupts leaves a temporary directory. A later encode or sweep removes it.

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[streams] enabled` | `true` | Allows probe, HLS, and playback of original files. The web app hides play buttons when it is false. |
| `[streams] downloads` | `true` | Allows `download=true`. The web app hides download buttons when it is false. |
| `[streams] hls_cache_max_gb` | `20.0` | Size limit of the HLS cache in GiB. Zero or less turns the sweep off. |
| `[streams] max_transcodes` | `2` | Encodes that can run at the same time in one process. Zero means no limit. |
| `[streams] hls_cache_max_age_days` | `30` | Age limit of an HLS copy in days. Zero or less turns the sweep off. |
| `[playback] continue_watching` | `true` | Allows the Continue Watching route and row. |
| `MIRAMEDIA_HLS_CACHE` (environment) | `/app/images/hls` | Root directory of the HLS cache. |

An administrator can change the `[streams]` and `[playback]` keys in **System**, **Settings**, **Playback**. An old `watchlists.continue_watching` value moves to `[playback]`. An explicit `[playback]` value wins. See [configuration](../configuration.md).

`GET /api/v1/features` reports `streaming`, `downloads`, and `continue_watching` to the web app.

## User interface

| Screen | Route | What the user can do |
|---|---|---|
| Dashboard | `/dashboard` | Resume an item in Continue Watching, or mark it as watched or unwatched (`web/src/components/continue-watching-row.tsx`). |
| Movie detail | `/dashboard/movies/[movieId]` | Play or download an imported file, and set the watched state. |
| Show detail | `/dashboard/shows/[showId]` | Play or download an episode file. Set the watched state of an episode or a season (`web/src/components/shows/show-tree-section.tsx`, `web/src/components/watchlists/watched-batch-menu.tsx`). |
| Watch Next and watchlists | See [watchlists](watchlists.md) | Play or resume an item, and set the watched state. |
| Account | `/dashboard/account/settings` | Clear all viewing activity (`web/src/components/account/user-settings.tsx`). |
| System settings | `/dashboard/system/settings` | Change the keys of this domain (`web/src/app/(dashboard)/dashboard/system/settings/tabs/playback-tab.tsx`). |

Interface rules:

- The Continue Watching row needs `continue_watching` and `streaming`. An empty list shows nothing. An error shows a **Retry** button.
- The watched actions need the watchlists feature.
- A file row shows a download button only when the play button is not shown. The player dialog has its own download button.
- The player dialog stays mounted when the list behind it changes.

## Failure handling and invariants

- One user row lock serializes the playback writes of a user (`user_row_lock_statement`). Two users do not block each other.
- A manual state never changes as a result of playback.
- `play_count` never decreases, except when the user clears all viewing activity.
- Progress of a file disappears with the file. A watched state disappears with the title.
- A client disconnect never stops an encode that another request uses.
- A crash during an encode never leaves a directory with `.complete` in the cache, except after ffmpeg finished.
- When the publish rename fails, the service logs the error. The next request can start a new encode.
- When Continue Watching is off, progress, watched states, and Watch Next still work.
- When a probe, an HLS playlist, or subtitles fail, the player still tries the original file. Exceptions: a browser that needs the remux for HLS but has no WebCodecs or Media Source Extensions, and a remux that fails after its start. The player then shows an error.

## Security

- The router dependency applies authentication to all routes of both routers.
- The user ID always comes from the session. No playback route accepts a user ID. A user cannot read or change the state of another user.
- An administrator has no route to read the playback state of another user.
- The file ID must match the title in the path, so an ID from another title does not work.
- `resolve_within` blocks path traversal in segment names. The language pattern and a second check block it in subtitle names.
- ffmpeg starts with an argument list and no shell.
- Original file responses use `Cache-Control: private`. HLS playlist responses use `private` or `no-store`. Segment and subtitle responses use `private, no-store`.
- The [prune](prune.md) domain reads the watched states of all users in the server. It does not go through these routes.

## Tests

| Topic | Files |
|---|---|
| File binding, gates, download header | `tests/test_stream_file_binding.py` |
| Path resolution and inventory | `tests/test_streams_resolve.py` |
| Probe and playlist rendering | `tests/test_streams_probe_hls.py`, `tests/test_hls_partial_playlist.py` |
| Session release | `tests/test_streams_hls_session_release.py` |
| Subtitle language check | `tests/test_streams_language_validation.py` |
| Encode process, cancel, shutdown | `tests/test_transcode.py`, `tests/test_hls_inflight.py`, `tests/test_startup_teardown.py` |
| Cache sweep | `tests/test_hls_cache_eviction.py`, `tests/test_scheduler_maintenance_tasks.py` |
| Completion rules | `tests/test_playback_completion.py` |
| Playback service and routes | `tests/test_playback_service.py`, `tests/test_playback_router.py` |
| Locks and play counts | `tests/test_playback_atomic_play_count.py`, `tests/test_playback_watch_count.py` |
| PostgreSQL behavior | `tests/integration/test_playback_continue.py`, `tests/integration/test_playback_up_next.py`, `tests/integration/test_playback_watched.py` |
| Browser remux | `web/src/lib/mediabunny.test.ts`, `web/src/lib/mediabunny-start.test.ts` |
| Player and subtitles | `web/src/components/video-player-dialog.test.tsx`, `web/src/lib/video-player-subtitles.test.ts`, `web/src/lib/media-download.test.ts` |
| Progress reporter and watched hooks | `web/src/hooks/use-playback-progress.test.ts`, `web/src/hooks/use-watched-state.test.ts`, `web/src/components/continue-watching-row.test.tsx` |
| Browser flow | `web/e2e/playback-progress.spec.ts` |

Test gaps:

- No test in this list asserts the 206, 416, and `If-Range` behavior. That behavior comes from Starlette.
- No test runs a real ffmpeg encode or plays media on a physical iOS device.

## Known gaps

Defects:

- `fallbackToMediabunny` in `web/src/components/video-player-dialog.tsx` aborts the current load and does not restart the subtitle requests. Subtitles that are still loading at that moment are lost.
- The player labels every subtitle as `text/vtt`. The server sends `.ass`, `.ssa`, and `.sub` files unchanged, so the browser cannot show them as WebVTT.
- `_encode_hls` in `miramedia/streams/transcode.py` leaves the temporary directory when ffmpeg cannot start, and when a cancellation arrives before the process start. `_finish_hls_drain` leaves it when the publish rename fails. A later encode or sweep removes it after 1 hour.
- `_wait_for_playlist_start` in `miramedia/streams/transcode.py` raises an error without the ffmpeg output. When ffmpeg fails before the first segment, the log does not show the cause.
- `evictOldData` in `web/src/lib/mediabunny.ts` drops the waiting chunk when `SourceBuffer.remove` throws an error. The loss of a chunk can break later appends.
- `createProgressReporter` in `web/src/hooks/use-playback-progress.ts` can send an old sample after a newer one. This occurs when a request fails while a newer sample waits in the send queue. If the newer sample is the end of the video, the old sample can set the file back to incomplete.

Limits:

- Direct play depends on the extension only. An MP4 file with a codec that the browser cannot decode gets no HLS copy.
- The ffmpeg command sets no pixel format, no track selection, and no scale. The effect on 10-bit sources is not verified.
- HLS cache key and readiness checks do file system calls on the event loop.
- The browser remux checks for decoders but not for `AudioEncoder`, which the AAC step needs. It does not encode video, so it cannot play a video codec that the browser cannot decode.
- The player started from Continue Watching, Watch Next, or a watchlist gets no subtitle languages and shows no subtitles.
- The client has no `pagehide` or `visibilitychange` handler. Closing the browser tab can lose the last 10 seconds of progress.
- A seek back to the first 5 seconds does not reset the saved position, because of REQ-PLAY-113.
- Continue Watching can show the same title two times when two of its files have progress. It also shows a title that the user marked as watched elsewhere, until its progress is deleted.
- Each accepted progress write after completion moves `watched_at` forward.
- The web app does not call `GET /api/v1/playback/watched`, `DELETE /api/v1/playback/watched`, or `DELETE /api/v1/playback/progress/all`. `useWatchedState` has no caller. A user cannot clear a manual state in the interface.
- No screen renders `ShowWatchedMenu` from `web/src/components/watchlists/watched-batch-menu.tsx`. A user cannot mark a whole show in the interface. The route `PUT /api/v1/playback/watched/show` has no other caller in the web app.
- Outside the atomic action, the removal from custom lists runs after the commit of the watched state. A failure can leave the title in a list.

Conflicts between the docs and the code:

- `web/content/docs/features/streaming.mdx` says that playback tries the original file first. The player prefers a published HLS copy.
- `web/content/docs/user-guide/playing-media.mdx` says that Mediabunny plays the HLS copy "without re-encoding on the client". The browser remux always encodes the audio to AAC.
- `web/content/docs/features/streaming.mdx` and `web/content/docs/user-guide/playing-media.mdx` mention re-encoding in the browser without a limit. Only the audio is encoded again.
- `web/content/docs/advanced-features/performance.mdx` says that the probe returns an HLS URL for other containers. The probe returns it only after the encode is complete.
- `web/content/docs/configuration/streams.mdx` says that `enabled = false` also stops subtitles, and later says that either switch allows them. The code allows subtitles when either switch is on.

Not verified:

- Playback on a physical iOS device.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-PLAY-01 | Optional access control for streams and downloads. A rule limits which users can stream or download which titles. A feature flag controls it. The household default stays a shared library, and existing users keep access. The rule must cover direct access by ID, HLS, subtitles, and downloads, with tests for each. It must not break the Sonarr and Radarr compatible routes that Bazarr uses. The recorded work is a design document only, and that document does not exist. | Candidate | Plan 513 (local plan) |
| FUT-PLAY-04 | HLS file checks in a worker thread. The cache key must keep the path, the modification time, and the size. A short memory cache is allowed when its key includes the time and the size. | Candidate | Plan 491 (local plan) |
| FUT-PLAY-05 | API token access to playback. The scope `playback:write` exists but opens no route. The design gives playback writes to this scope. Streams stay session-only. | Planned | Design 388 (local plan), partly shipped |
| FUT-PLAY-06 | Watch Next additions that the design deferred: a percent-watched badge for each show, shows that the user never started, and absolute episode order for anime. | Candidate | Design 310 (local plan) |
| FUT-PLAY-07 | A server check of the playback duration. The service compares the client value with the real file length before it sets the completed flag. | Candidate | Plan 275 (local plan) |
| FUT-PLAY-08 | Subtitles in every player entry point, and subtitle recovery after the fallback to the browser remux. | Proposal | Gaps in this spec |
| FUT-PLAY-09 | A limit on concurrent HLS encodes. | Proposal | No plan |

### Open questions

- What is the unit of access control: a library or a title?
- Do hidden titles also leave search results, watchlists, and requests?
- Does the access rule default to allow or to deny when open registration is on?
- Does the API need a stream-read token scope? The design asks for a security review first.
