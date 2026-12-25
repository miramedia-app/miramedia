# Subtitles

| | |
|---|---|
| Status | Shipped. Native search is on by default. The Bazarr integration is off by default. |
| Code | `miramedia/subtitles/`, `web/src/components/subtitle-search-dialog.tsx`, `web/src/lib/subtitle-search-batch.ts` |
| API prefix | `/api/v1/subtitles`. The arr shim uses `/sonarr/api` and `/radarr/api` at the site root. |
| Baseline | Version 1.2.0 |

## Purpose

The subtitles domain finds, downloads, lists, and deletes subtitle files for imported movies and episodes. Native search works without an account. It asks several subtitle providers through the subliminal library and saves the best result next to the video file.

An operator can use Bazarr in place of native search or together with it. For Bazarr, MiraMedia serves a read-only API that has the shape of Sonarr and Radarr. MiraMedia also tells Bazarr about each new import.

## Scope and ownership

This domain owns:

- The subtitle status and the list of subtitle files for a movie, an episode, or a show.
- Native search, provider selection, and the vendored provider plugins.
- The missing-subtitle scan.
- Deletion of one subtitle file.
- The arr shim, its key, and its ID map.
- The webhook that MiraMedia sends to Bazarr after an import.
- The size limits and archive limits for subtitle downloads.

This domain does not own:

- Subtitle files that arrive inside a release. The importer links them. See [imports](imports.md) and [library](library.md).
- Subtitle delivery to the player and the SRT to WebVTT conversion. See [streaming and playback](streaming-and-playback.md).
- The per-title `subtitle_languages` columns and the routes that set them. See [library](library.md).
- Embedded subtitle tracks during an encode. See [encode](encode.md).
- The Cloudflare bypass that the `subsource` provider uses. See [indexers](indexers.md).
- The task runtime and the lanes. See [background jobs](../background-jobs.md).

## Concepts

| Term | Meaning |
|---|---|
| Subtitle file | A file with the extension `.srt`, `.vtt`, `.ass`, `.ssa`, or `.sub` in the media directory. |
| Desired languages | The language codes in `[subtitles] desired_languages`. |
| Available languages | The language codes that the file names on disk show. |
| Missing languages | The desired languages that are not in the available languages. |
| Native search | A search through subliminal and the enabled providers. |
| Provider | One subtitle source. Each provider has a config section under `[subtitles.native]`. |
| First-party provider | A provider that this project wrote or adapted in `miramedia/subtitles/providers/`: `subdl`, `subsource`, and `yifysubtitles`. |
| Vendored plugin | A copied provider file in `miramedia/subtitles/plugins/vendored/`. The project keeps the copy unchanged. |
| Plugin adapter | The code in `miramedia/subtitles/plugins/adapter.py` that makes a vendored plugin look like a subliminal provider. |
| Arr shim | The read-only API in `miramedia/subtitles/arr_shim/` with the shape of the Sonarr v3 and Radarr v3 APIs. |
| Shim key | The value of `[subtitles.bazarr] shim_api_key`. Bazarr sends it on each shim request. |
| Arr ID | The integer that the shim gives to a MiraMedia UUID. |
| File stem candidates | The file name stems that the naming rules can produce for one title. The current template gives the first stem. The built-in default gives the second stem. |

The files on disk are the only source for the subtitle status. The database records do not affect the status.

### Provider list

`miramedia/subtitles/service.py` (`PROVIDER_MAP`) maps each config section to a subliminal provider name. The two names are equal for every provider.

| Provider | Config section | Origin | Default | Credentials | Media |
|---|---|---|---|---|---|
| `gestdown` | `[subtitles.native.gestdown]` | subliminal | On | None | Episodes |
| `tvsubtitles` | `[subtitles.native.tvsubtitles]` | Vendored plugin | On | None | Episodes |
| `yifysubtitles` | `[subtitles.native.yifysubtitles]` | First-party | On | None | Movies with an IMDb ID |
| `subtitlecat` | `[subtitles.native.subtitlecat]` | Vendored plugin | On | None | Movies and episodes |
| `subf2m` | `[subtitles.native.subf2m]` | Vendored plugin | On | None | Movies and episodes |
| `isubtitles` | `[subtitles.native.isubtitles]` | Vendored plugin | On | None | Movies and episodes |
| `my_subs` | `[subtitles.native.my_subs]` | Vendored plugin | On | None | Movies and episodes |
| `embeddedsubtitles` | `[subtitles.native.embeddedsubtitles]` | Vendored plugin | On | None | Movies and episodes |
| `opensubtitlescom` | `[subtitles.native.opensubtitlescom]` | subliminal | Off | `username` and `password` | Movies and episodes |
| `addic7ed` | `[subtitles.native.addic7ed]` | subliminal | Off | `username` and `password` | Episodes |
| `subdl` | `[subtitles.native.subdl]` | First-party | Off | `api_key` | Movies and episodes |
| `subsource` | `[subtitles.native.subsource]` | First-party | Off | `api_key` | Movies and episodes |
| `napiprojekt` | `[subtitles.native.napiprojekt]` | subliminal | Off | None | Movies and episodes |
| `subtis` | `[subtitles.native.subtis]` | subliminal | Off | None | Movies |
| `subtitulamos` | `[subtitles.native.subtitulamos]` | subliminal | Off | None | Episodes |

## Data model

### `subtitle_record`

`miramedia/subtitles/models.py` (`SubtitleRecord`). One row records one language that native search downloaded for one item.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Primary key. The service creates a random UUID. | Primary key |
| `media_type` | string | `movie` or `episode`. | Not null |
| `episode_id` | UUID | The episode. | Foreign key to `episode.id`, delete cascade, nullable |
| `movie_id` | UUID | The movie. | Foreign key to `movie.id`, delete cascade, nullable |
| `language` | string | The language code. | Not null |
| `source` | string | The origin of the file. | Not null |
| `provider` | string | The provider name. | Nullable |
| `downloaded_at` | timestamp with time zone | The download time. | Not null, default `now()` |

The check constraint `subtitle_record_episode_xor_movie` requires exactly one of `episode_id` and `movie_id`. Four indexes exist: `ix_subtitle_record_episode_id`, `ix_subtitle_record_movie_id`, `ix_subtitle_record_episode_language`, and `ix_subtitle_record_movie_language`. No unique constraint exists for one item and one language.

A record has no state column and no state changes.

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| Row exists | Native search reported a download of this language. | Row removed | `SubtitleService.search_episode_subtitles` and `SubtitleService.search_movie_subtitles` insert the row. The delete cascade of the episode or movie removes it. |

The model comment names four `source` values: `native`, `bazarr`, `torrent_import`, and `manual`. The code writes only `native`. The code never sets `provider`.

### `arr_id_map`

`miramedia/subtitles/arr_ids.py` (`ArrIdMap`). One row gives one MiraMedia entity a stable integer for Bazarr.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | integer | The arr ID. | Primary key, autoincrement |
| `entity_type` | string | `series`, `episode`, `episode_file`, `movie`, or `movie_file`. | Not null |
| `entity_uuid` | UUID | The MiraMedia ID of the entity. | Not null |

The unique constraint `uq_arr_id_map_entity` covers `entity_type` and `entity_uuid`. All entity types share one integer sequence. The table has no foreign key to the media tables. A row stays after its entity is deleted.

### Related tables

- `media_file_inventory` caches the path of a subtitle file with the kind `subtitle`. The streaming routes write these rows. The shim reads video sizes from it. See [streaming and playback](streaming-and-playback.md).
- The `show` and `movie` tables hold `subtitle_languages`. See [library](library.md).

The full schema is in the [data model](../data-model.md).

## Behavior

### Subtitle status and file list

`miramedia/subtitles/service.py` computes the status from file names. It does not read the subtitle content.

1. The service loads the item and its directory. For an episode, this is the season directory.
2. The service makes the file stem candidates with an unknown quality and empty name parts.
3. The service scans the directory in a worker thread.
4. A file matches when its name starts with a stem and ends with `.<two or three letters>.<extension>`. The match ignores case.
5. The service returns the letters in lower case as the language.

The show routes scan each season directory once and run the scans in parallel. The show status also states whether each episode has a video file on disk.

| ID | Requirement |
|---|---|
| REQ-SUB-001 | The service must accept only the extensions `.srt`, `.vtt`, `.ass`, `.ssa`, and `.sub` as subtitle files. |
| REQ-SUB-002 | The service must take the language from the last dot-separated segment before the extension, and that segment must have two or three letters. |
| REQ-SUB-003 | The service must match files against the stems of the current naming template and of the built-in default template. |
| REQ-SUB-004 | The service must list a file one time when more than one stem matches it. |
| REQ-SUB-005 | The missing languages must be the desired languages, in configured order, without the languages on disk. The comparison uses the exact code, so a file with `eng` does not supply `en`. |
| REQ-SUB-006 | The status must use the global `[subtitles] desired_languages` list for every title. |
| REQ-SUB-007 | The show status must accept the optional filters `season_number` and `episode_number`. |
| REQ-SUB-008 | The show file list must omit episodes that have no subtitle file. |
| REQ-SUB-009 | An episode or movie status request for an unknown ID must return HTTP 200 with no available languages and all desired languages as missing. |
| REQ-SUB-010 | A file list request for an unknown ID must return HTTP 200 with an empty result. |

### Search for one item

A search request runs in the HTTP request. The response comes after the provider search ends.

1. The service stops with an empty result when `[subtitles.native] enabled` is `false`.
2. The service computes the missing languages. It stops when none are missing.
3. The service selects one video file.
   - For an episode, it uses the first imported `episode_file` row that resolves to a file. If none resolves, it looks for a file by stem.
   - For a movie, it looks for a file by stem in the movie directory.
4. The service commits and releases the database session.
5. A worker thread runs the subliminal search and saves the files.
6. The service inserts one `subtitle_record` row for each downloaded language.
7. The route returns `downloaded` (a list of language codes) and `count`.

The search chooses a provider file automatically. No route lists candidates, and no route lets a user choose one.

| ID | Requirement |
|---|---|
| REQ-SUB-020 | A search must do nothing and return an empty list when native search is disabled. |
| REQ-SUB-021 | A search must request only the missing languages. |
| REQ-SUB-022 | An episode search must prefer the path of an imported file row over a match by stem. |
| REQ-SUB-023 | A search must release the database session of the subtitle service before it contacts a provider. In the auto-import follow-up, the separate session of the show service or the movie service stays open. See [Known gaps](#known-gaps). |
| REQ-SUB-024 | A search must return an empty list when no video file exists. |
| REQ-SUB-025 | A search must accept video files with the extensions `.mp4`, `.mkv`, `.avi`, `.webm`, `.mov`, `.m4v`, `.ts`, and `.wmv` when it matches by stem. |
| REQ-SUB-026 | A search must save one record with `source` set to `native` for each language that it reports as downloaded. |

### Provider selection and scoring

`SubtitleService._download_subtitles_subliminal` builds the provider list for each search from the current config.

1. The service registers the vendored plugins and the first-party providers with subliminal.
2. The service converts each language code. It tries ISO 639-1 first and ISO 639-3 second. It logs and skips a code that fails both.
3. subliminal reads the video file name. The service adds the stored year and the stored IMDb ID when the file name does not supply them.
4. The service adds each enabled provider that has its required credentials.
5. subliminal scores the results and downloads the best valid subtitle for each language. No minimum score applies.
6. When the first search downloads no valid subtitle, the service searches once more without the year.
7. subliminal saves the files next to the video.

| ID | Requirement |
|---|---|
| REQ-SUB-030 | The search must use only providers that have `enabled` set to `true`. |
| REQ-SUB-031 | The search must skip `subdl` and `subsource` when `api_key` is empty. |
| REQ-SUB-032 | The search must skip `opensubtitlescom` and `addic7ed` when `username` or `password` is empty. |
| REQ-SUB-033 | The search must return an empty list when no provider is usable. |
| REQ-SUB-034 | The search must retry exactly one time without the year when the first search downloads no valid subtitle in any language. It must not retry when the first search raises an error. |
| REQ-SUB-035 | The search must try the next candidate when a download fails or the content is not a valid subtitle. |
| REQ-SUB-036 | A failure of one provider in subliminal must not stop the other providers. |
| REQ-SUB-037 | The subliminal cache must be a memory cache in the process when nothing else configured it. |
| REQ-SUB-038 | The config loader must drop the removed sections `bsplayer` and `opensubtitles` without an error. |

### First-party providers

`miramedia/subtitles/providers/__init__.py` registers the three providers.

| Provider | Search method | Limits |
|---|---|---|
| `subdl` | Calls the SubDL JSON API with the key as a query parameter. Uses the IMDb ID when known, else the title. Skips season packs. | 30 results. 30 seconds for each request. |
| `subsource` | Calls the Subsource v1 JSON API with the `X-API-Key` header through the shared Cloudflare session. Finds the title first, then lists the subtitles for each language. | Title similarity of at least 0.7, with 0.1 added for an equal year. 200 results. 20 seconds for a search request. 30 seconds for a download. |
| `yifysubtitles` | Reads the HTML page for the IMDb ID on `yifysubtitles.ch`. Sorts by rating. | 10 seconds for a page. 30 seconds for a download. |

| ID | Requirement |
|---|---|
| REQ-SUB-040 | `subdl` and `subsource` must raise a configuration error when the key is empty. |
| REQ-SUB-041 | `subdl` must not log a request URL or an exception text that can contain the key. |
| REQ-SUB-042 | `subsource` must accept an episode result only when a release name contains the `SxxExx` tag of the episode. |
| REQ-SUB-043 | `yifysubtitles` must return no results for a movie without an IMDb ID. |
| REQ-SUB-044 | A first-party provider must return no results for a network error or an HTTP error. `subdl` and `subsource` must do the same for a response that is not JSON. When the list request of `subsource` fails for one language, the results of the other languages remain. |
| REQ-SUB-144 | A request of a first-party provider must go only to the domain of the provider or a subdomain, with HTTPS on port 443. Each redirect must follow the same rule, and at most 5 redirects are allowed. |
| REQ-SUB-145 | A request of a first-party provider must stop after 120 seconds in total. The total includes the connection, the redirects, and the body. |
| REQ-SUB-146 | A first-party provider must stop the read of a response body at 10 MiB. |

### Vendored plugins

The plugins come from the MIT-licensed repository `LavX/bazarr-provider-catalog`. Each plugin is one file, not a directory.

| Plugin file | Config section |
|---|---|
| `miramedia/subtitles/plugins/vendored/subtitlecat.py` | `[subtitles.native.subtitlecat]` |
| `miramedia/subtitles/plugins/vendored/subf2m.py` | `[subtitles.native.subf2m]` |
| `miramedia/subtitles/plugins/vendored/isubtitles.py` | `[subtitles.native.isubtitles]` |
| `miramedia/subtitles/plugins/vendored/my_subs.py` | `[subtitles.native.my_subs]` |
| `miramedia/subtitles/plugins/vendored/tvsubtitles.py` | `[subtitles.native.tvsubtitles]` |
| `miramedia/subtitles/plugins/vendored/embeddedsubtitles.py` | `[subtitles.native.embeddedsubtitles]` |

`miramedia/subtitles/plugins/__init__.py` holds the registry: the provider ID, the plugin class, the language list, and the media types. The registry removes the built-in subliminal `tvsubtitles` provider and registers the plugin under the same name. The built-in provider calls an endpoint that no longer exists.

The adapter runs each plugin inside the MiraMedia process. A plugin returns either subtitle content or an archive. The adapter checks both.

The adapter chooses an archive member in this order:

1. The member that the plugin names, when it exists in the archive.
2. The decision of the plugin function `select_archive_member`, when the plugin sets `select_member`.
3. The member that matches the episode hint.
4. The only subtitle member.

| ID | Requirement |
|---|---|
| REQ-SUB-050 | A vendored plugin file must be identical to its upstream file at the commit in `UPSTREAM_COMMIT`. Behavior changes go in the adapter. |
| REQ-SUB-051 | The adapter must limit each response body that a plugin receives to 10 MiB. |
| REQ-SUB-052 | The adapter must refuse to start a network plugin when it finds no HTTP function that it can limit. The offline plugin `embeddedsubtitles` is exempt. |
| REQ-SUB-053 | The read limit must apply only to plugin modules. It must not change the process-wide `urlopen`. |
| REQ-SUB-054 | The adapter must refuse an archive when `archive_sha256` is missing or does not match. |
| REQ-SUB-055 | The adapter must refuse RAR and 7z archives and log a warning. Only ZIP is supported. |
| REQ-SUB-056 | The adapter must never select an archive member with an absolute path, a drive letter, a null byte, or a `..` segment. |
| REQ-SUB-057 | The adapter must return no subtitle when an archive has several subtitle members and no hint selects one. |
| REQ-SUB-058 | The adapter must ignore the encoding that a plugin reports. |
| REQ-SUB-059 | When a search requests `por`, `spa`, or `zho`, the adapter must also request the variant of that language from `embeddedsubtitles`, `my_subs`, and `tvsubtitles`. The variants are `por` with `BR`, `spa` with `MX`, and `zho` with `TW`. |
| REQ-SUB-060 | An exception in a plugin search or download must become a warning in the log and an empty result. |

The adapter drops the country from the result. A Brazilian Portuguese track that answers a request for `pt` is saved as `pt`.

### Embedded subtitles

`embeddedsubtitles` reads subtitle tracks from the local video file. It uses no network.

1. The plugin runs `ffprobe` with a 30 second timeout and lists the subtitle tracks.
2. The plugin returns the text tracks (ASS, SubRip, WebVTT, and MOV text) in a requested language. It reports a hash match, so a track gets the highest possible score. It ignores image tracks.
3. The plugin runs `ffmpeg` with a 600 second timeout and extracts the selected track.
4. MiraMedia saves the track as a separate file next to the video.

| ID | Requirement |
|---|---|
| REQ-SUB-065 | The plugin must return no results when the video file does not exist or `ffprobe` fails. |
| REQ-SUB-066 | The extracted content must obey the 5 MiB limit for one subtitle. |
| REQ-SUB-147 | The adapter must give the plugin an absolute path of the video, so that a file name with a colon works. |

### File names and language codes

Native search uses the subliminal defaults. The file name is the video file name without its extension, then the language, then the extension of the subtitle format. For example, `Movie (2020) - 1080P.en.srt`.

The language is the ISO 639-1 code. When babelfish has no two-letter code for the language, the response and the record use the three-letter code. subliminal changes CRLF line endings to LF and writes the other bytes unchanged. It does not convert the format or the encoding. It does not add a mark for hearing-impaired subtitles.

The importer uses its own names for subtitles from a release: the video stem, the language, an optional `.forced` or `.sdh` flag, an optional number, and the extension. See [library](library.md).

| ID | Requirement |
|---|---|
| REQ-SUB-070 | Native search must save the file in the directory of the video file. |
| REQ-SUB-071 | Native search must save at most one file for each language in one search. |
| REQ-SUB-072 | Native search must keep the original encoding of the subtitle. It changes only CRLF line endings to LF, for every provider. |

### Decoder limits

`miramedia/subtitles/bounded_decode.py` decodes the downloads of the first-party providers and the archives of the vendored plugins.

| Limit | Value |
|---|---|
| Response or archive size | 10 MiB |
| Entries in one ZIP file | 64 |
| Uncompressed size of the selected member | 5 MiB |
| Compression ratio of a member | 100 |

| ID | Requirement |
|---|---|
| REQ-SUB-075 | The decoder must reject a response that is larger than 10 MiB. |
| REQ-SUB-076 | The decoder must reject a ZIP file with more than 64 entries. |
| REQ-SUB-077 | The decoder must reject an encrypted member, a member larger than 5 MiB, a member with a compression ratio above 100, and a member with a compression method other than stored or deflate. |
| REQ-SUB-078 | The decoder must count the bytes during decompression, so a false size in the ZIP header does not bypass the limit. |
| REQ-SUB-079 | The decoder must keep archive members in memory. It must not write them to disk. |

The decoder treats a response that starts with `PK` as a ZIP file. It treats any other response as raw subtitle text. subliminal then detects the encoding and checks that the text is a valid subtitle. This domain does not parse XML.

### Search from the season dialog

The season dialog does a batch search in the browser. No batch route exists.

1. The dialog loads the show status for one season or for all seasons.
2. The user selects **Search All Missing**.
3. The browser sends one search request for each downloaded episode with a missing language.
4. The browser reloads the status and shows one summary message.

| ID | Requirement |
|---|---|
| REQ-SUB-080 | The dialog must run at most 5 episode searches at the same time. |
| REQ-SUB-081 | One failed search must not stop the other searches. |
| REQ-SUB-082 | The summary must count episodes, not language files. |
| REQ-SUB-083 | A failed status reload must add a second message. It must not replace the search summary. |

### Missing-subtitle scan

`scan_missing_subtitles_task` runs the scan on a schedule. `/api/v1/subtitles/scan` runs the same service method in the HTTP request.

1. The scan stops when native search is disabled.
2. The scan lists every episode with at least one imported file row.
3. The scan lists every movie that has a file row and a matching video file on disk.
4. The scan runs the search for each item. It opens a new service and a new database session for each item.
5. The scan finishes the episodes first and then the movies, in groups of 200.

| ID | Requirement |
|---|---|
| REQ-SUB-090 | The scan must run at most 4 item searches at the same time. `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY` changes the number. |
| REQ-SUB-091 | An invalid value for `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY` must fall back to 4. A value below 1 must become 1. |
| REQ-SUB-092 | A failure for one item must be logged and must not stop the scan. |
| REQ-SUB-093 | A scheduled run must be skipped when another scheduled run holds the `scan_subtitles` lock in the same process. |
| REQ-SUB-094 | The manual scan route must wait for the scan and then return `scan complete`. It returns the same result when native search is disabled or when the scan cannot list the items. |

### Search after an import

The importer starts a search after it imports an episode file or a movie file. The search runs before the import call returns. A scan import also runs `miramedia/imports/followup.py` (`run_post_import_completion`). For a show, the follow-up searches every episode that has a file row, not only the new files.

| ID | Requirement |
|---|---|
| REQ-SUB-100 | A subtitle search failure after an import must not fail the import. |
| REQ-SUB-101 | The follow-up must skip episodes without a file row. |

### Delete one subtitle file

A superuser deletes one file with its `file_name`. The delete removes the file from disk. It does not remove the `subtitle_record` row.

| ID | Requirement |
|---|---|
| REQ-SUB-110 | The delete must refuse a `file_name` that is not a plain file name. This includes an empty name, `.`, `..`, and a name with a directory part. |
| REQ-SUB-111 | The delete must refuse a file without a subtitle extension. |
| REQ-SUB-112 | The delete must refuse a file that the file list of the item does not contain. |
| REQ-SUB-113 | The delete must refuse a symbolic link and any target that is not a regular file. |
| REQ-SUB-114 | The delete must release the database session before it changes the disk. |
| REQ-SUB-115 | A second delete of the same file must succeed and do nothing. |
| REQ-SUB-116 | A refused delete must log a warning and return HTTP 204. |

No upload route exists.

### Playback of subtitles

[Streaming and playback](streaming-and-playback.md) owns the two subtitle stream routes: `/api/v1/streams/subtitles/movies/{movie_id}/{language}` and `/api/v1/streams/subtitles/episodes/{episode_id}/{language}`. The routes convert `.srt` to WebVTT and send other formats unchanged. The conversion rejects a file above 5 MiB with HTTP 413.

The stream routes use a stricter file match than the file list. The name must be exactly the stem of the selected video file, the language, and the extension.

### Bazarr import webhook

After an import, MiraMedia sends the inbound `Download` webhook of Bazarr.

1. The service stops when `[subtitles.bazarr] enabled` is `false`.
2. The service gets or creates the arr IDs for the item and its file.
3. The service releases the database session.
4. The service posts to `/api/webhooks/sonarr` or `/api/webhooks/radarr` on the Bazarr URL.

| ID | Requirement |
|---|---|
| REQ-SUB-120 | The webhook must send `eventType` set to `Download` with arr IDs. |
| REQ-SUB-121 | The follow-up of a scan import must send one webhook for all imported episode files of the show. The import of each file has already sent its own webhook, so Bazarr gets both. |
| REQ-SUB-122 | The webhook must use a 30 second timeout and the `X-API-KEY` header. It must not follow a redirect. A redirect counts as a failure, so the Bazarr URL must be the final address. |
| REQ-SUB-123 | A webhook failure must be logged. It must not fail the import, and MiraMedia must not retry it. |

### Arr shim

The shim lets Bazarr read the library as if MiraMedia were Sonarr and Radarr. Bazarr then writes subtitle files to disk. MiraMedia finds them the next time it reads the directory.

`miramedia/main.py` always mounts the shim. The setting `[subtitles.bazarr] enabled` does not control it. The shim answers when a shim key is set.

A list response reads the whole library. It has no pagination. A file appears only when its path resolves and its size is above zero.

| ID | Requirement |
|---|---|
| REQ-SUB-130 | Every route in the shim routers must require the shim key. |
| REQ-SUB-131 | The shim must accept the key from the `apikey` query parameter or from the `X-Api-Key` header. The query parameter wins when it is not empty. |
| REQ-SUB-132 | The shim must return HTTP 401 for each request when no shim key is configured. |
| REQ-SUB-133 | The shim must compare the key as UTF-8 bytes in constant time. |
| REQ-SUB-134 | The shim must limit failed key checks to 30 in 60 seconds for each client address. The number is divided between the worker processes. More failures return HTTP 429. Requests do not count when no shim key is configured. |
| REQ-SUB-135 | An arr ID must stay the same for the same entity. |
| REQ-SUB-136 | Two requests that create the same arr ID at the same time must both get the stored value. |
| REQ-SUB-137 | An unknown arr ID must return HTTP 404. The two history routes do not check the ID and return an empty list. |
| REQ-SUB-138 | `hasFile` must be `true` only when the shim knows the arr ID, the path, and a positive size of the file. |
| REQ-SUB-139 | `monitored` must be the opposite of the `skipped` flag of the item. |
| REQ-SUB-140 | For a movie with several imported files, the shim must select the file row with the best quality. When that file does not resolve on disk, the movie must show no file, and the shim does not try another file. |
| REQ-SUB-141 | With a valid shim key, a path below `/sonarr/api/` or `/radarr/api/` with a trailing slash that no shim route matches must redirect with HTTP 307 to the same path without the trailing slashes. The paths `/sonarr/api/` and `/radarr/api/` themselves return HTTP 404. |
| REQ-SUB-142 | An unknown path below `/sonarr/api/` or `/radarr/api/` without a trailing slash must return HTTP 404 with JSON when the shim key is valid. In the Docker image, a GET request for any other path below `/sonarr/` or `/radarr/` must return the same 404 without a key check. The shim must not return the web app. |
| REQ-SUB-143 | The shim must report a configured library root that does not exist yet as accessible. |

The shim sends fixed or empty values for data that MiraMedia does not have:

- The version is `4.0.0.0` for Sonarr and `5.0.0.0` for Radarr. The instance name is `MiraMedia`.
- `tvdbId` is 0 for a show whose metadata provider is not `tvdb`. `tmdbId` is 0 for a movie whose metadata provider is not `tmdb`.
- The audio language is always English. The scene name is always null.
- `images`, `alternateTitles`, and `tags` are empty. `seriesType` is always `standard`.
- One quality profile exists, with the ID 1 and the name `MiraMedia`.

The shim does not implement:

- Any write operation, command, or release grab.
- SignalR. Bazarr logs reconnect attempts.
- The queue, wanted, and calendar endpoints.
- Real history and real tags.

## API

All routes in this table are in `miramedia/subtitles/router.py`. "User" is `current_active_user`. "Superuser" is `current_superuser`. Personal API tokens get HTTP 403 on each route, because no route declares a token scope.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/subtitles/shows/{show_id}/status` | User | Status of each episode. Optional query: `season_number`, `episode_number`. |
| GET | `/api/v1/subtitles/shows/{show_id}/files` | User | Subtitle files of all episodes, with the episode ID as key. |
| GET | `/api/v1/subtitles/episodes/{episode_id}/status` | User | Status of one episode. |
| GET | `/api/v1/subtitles/episodes/{episode_id}/files` | User | Subtitle files of one episode. |
| DELETE | `/api/v1/subtitles/episodes/{episode_id}/files` | Superuser | Delete one file. Required query: `file_name`. Returns 204. |
| POST | `/api/v1/subtitles/episodes/{episode_id}/search` | Superuser | Search and download the missing languages. |
| GET | `/api/v1/subtitles/movies/{movie_id}/status` | User | Status of one movie. |
| GET | `/api/v1/subtitles/movies/{movie_id}/files` | User | Subtitle files of one movie. |
| DELETE | `/api/v1/subtitles/movies/{movie_id}/files` | Superuser | Delete one file. Required query: `file_name`. Returns 204. |
| POST | `/api/v1/subtitles/movies/{movie_id}/search` | Superuser | Search and download the missing languages. |
| POST | `/api/v1/subtitles/scan` | Superuser | Run the missing-subtitle scan and wait for the end. |

### Arr shim routes

The shim routes are not in OpenAPI (`include_in_schema=False`). Each route uses the dependency `require_shim_api_key`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/sonarr/api/v3/system/status` | Fixed version and application name. |
| GET | `/sonarr/api/system/status` | The same payload on the legacy prefix. |
| GET | `/sonarr/api/v3/series` | All shows. |
| GET | `/sonarr/api/v3/series/{series_id}` | One show by arr ID. |
| GET | `/sonarr/api/v3/episode` | All episodes of one show. Required query: `seriesId`. Optional query: `includeEpisodeFile`, default `false`. |
| GET | `/sonarr/api/v3/episode/{episode_id}` | One episode by arr ID. Optional query: `includeEpisodeFile`, default `false`. |
| GET | `/sonarr/api/v3/episodeFile` | The imported files of one show. Required query: `seriesId`. |
| GET | `/sonarr/api/v3/episodeFile/{episode_file_id}` | One imported file by arr ID. |
| GET | `/sonarr/api/v3/rootfolder` | The configured show library roots, with the free space. |
| GET | `/sonarr/api/v3/tag` | Always an empty list. |
| GET | `/sonarr/api/v3/history` | Always an empty list. Required query: `eventType`, `episodeId`. |
| GET | `/sonarr/api/v3/qualityprofile` | One fixed profile. |
| GET | `/sonarr/api/qualityprofile` | The same payload on the legacy prefix. |
| GET, POST, PUT, DELETE, HEAD, OPTIONS, PATCH | `/sonarr/api/{rest}` | Catch-all. Redirects a trailing slash. Returns 404 for all other paths. |
| GET | `/radarr/api/v3/system/status` | Fixed version and application name. |
| GET | `/radarr/api/system/status` | The same payload on the legacy prefix. |
| GET | `/radarr/api/v3/movie` | All movies, each with its best imported file. |
| GET | `/radarr/api/v3/movie/{movie_id}` | One movie by arr ID. |
| GET | `/radarr/api/v3/rootfolder` | The configured movie library roots, with the free space. |
| GET | `/radarr/api/v3/tag` | Always an empty list. |
| GET | `/radarr/api/v3/history` | Always an empty list. Required query: `eventType`, `movieId`. |
| GET | `/radarr/api/v3/qualityprofile` | One fixed profile. |
| GET | `/radarr/api/qualityprofile` | The same payload on the legacy prefix. |
| GET, POST, PUT, DELETE, HEAD, OPTIONS, PATCH | `/radarr/api/{rest}` | Catch-all. Redirects a trailing slash. Returns 404 for all other paths. |

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `scan_missing_subtitles_task` | `background` | Every `[subtitles.native] scan_interval_hours` hours, at minute 0. The default is 6. | Search for all missing subtitles. | Each search reads the disk first and requests only the missing languages. |

The schedule exists when native search is disabled. The task then does nothing. An interval of 0 or less becomes 1 hour.

The project also has a weekly CI workflow for the vendored plugins. It is not an application task. See [Vendored plugin checks](#vendored-plugin-checks).

### Vendored plugin checks

`scripts/check_vendored_plugins.py` compares the local plugin files with the upstream repository through the GitHub API. `make vendored-check` runs it.

| Exit code | Meaning |
|---|---|
| 0 | The local files match the recorded commit, and upstream has no newer version. |
| 1 | Upstream changed or removed at least one plugin. |
| 2 | A local file differs from the recorded commit. |
| 3 | The check could not run. |

`.github/workflows/vendored-plugins.yml` runs the script each Monday at 06:17 UTC and on demand. It keeps one GitHub issue with the title "Vendored subtitle plugins differ from upstream". It opens or updates the issue for exit codes 1 and 2. It closes the issue for exit code 0. It fails for exit code 3.

To update a plugin:

1. Review the upstream changes.
2. Copy the upstream file without a change.
3. Set `UPSTREAM_COMMIT` in `miramedia/subtitles/plugins/vendored/__init__.py`.
4. Update the commit in the docstring of the same file.

## Configuration

`miramedia/subtitles/config.py` defines the keys. The [configuration](../configuration.md) spec describes how files, environment variables, and runtime settings combine.

| Key | Default | Effect |
|---|---|---|
| `[subtitles] desired_languages` | `["en"]` | The languages to find, as ISO 639-1 codes. |
| `[subtitles.native] enabled` | `true` | Turns native search on. |
| `[subtitles.native] scan_interval_hours` | `6` | The interval of the missing-subtitle scan. |
| `[subtitles.native.gestdown] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.tvsubtitles] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.yifysubtitles] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.subtitlecat] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.subf2m] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.isubtitles] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.my_subs] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.embeddedsubtitles] enabled` | `true` | Turns the provider on. |
| `[subtitles.native.opensubtitlescom] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.opensubtitlescom] username` | empty | Account name. Required. |
| `[subtitles.native.opensubtitlescom] password` | empty | Account password. Required. |
| `[subtitles.native.addic7ed] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.addic7ed] username` | empty | Account name. Required. |
| `[subtitles.native.addic7ed] password` | empty | Account password. Required. |
| `[subtitles.native.subdl] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.subdl] api_key` | empty | API key. Required. |
| `[subtitles.native.subsource] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.subsource] api_key` | empty | API key. Required. |
| `[subtitles.native.napiprojekt] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.subtis] enabled` | `false` | Turns the provider on. |
| `[subtitles.native.subtitulamos] enabled` | `false` | Turns the provider on. |
| `[subtitles.bazarr] enabled` | `false` | Turns the import webhook on. |
| `[subtitles.bazarr] url` | empty | The base URL of Bazarr. |
| `[subtitles.bazarr] api_key` | empty | The API key of Bazarr. |
| `[subtitles.bazarr] shim_api_key` | empty | The key that Bazarr sends to the shim. |

Each provider section accepts `enabled`, `username`, `password`, and `api_key`. A provider ignores the keys that the table does not list for it.

The subtitles feature is on when native search or Bazarr is on. No separate master switch exists. The loader accepts the legacy key `[subtitles] enabled`. When its value is `false`, the loader turns off each backend that has no explicit `enabled` value.

| Environment variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY` | `4` | The number of item searches that the scan runs at the same time. The process reads it once at import time. |

## User interface

| Place | Component | What the user can do |
|---|---|---|
| Movie page and show page, header | `web/src/components/media-actions-menu.tsx` | A superuser opens the subtitle dialog for the title. The button shows only when the subtitles feature is on. |
| Show page, season and episode rows | `web/src/components/shows/show-tree-section.tsx` | Open the subtitle dialog for one season or one episode. |
| Subtitle dialog | `web/src/components/subtitle-search-dialog.tsx` | See the available and missing languages. Select **Search & Download** for one item, or **Search All Missing** for a season or show. |
| Movie page and show page, file rows | `web/src/components/shows/show-tree-section.tsx`, `web/src/app/(dashboard)/dashboard/movies/[movieId]/client-page.tsx` | See each subtitle file and its language. A superuser can delete a file after a confirmation. |
| Video player | `web/src/components/video-player-dialog.tsx`, `web/src/lib/video-player-subtitles.ts` | Select a subtitle track. |
| Settings, **Subtitles** tab | `web/src/app/(dashboard)/dashboard/system/settings/tabs/subtitles-tab.tsx` | Set the languages, the scan interval, the providers, and the Bazarr connection. Generate a shim key. Copy the shim URLs. Test the Bazarr connection. |

The movie page and the show page get their subtitle files from the detail bundle of the title, not from the subtitle file routes.

The player downloads all tracks at the same time. Playback does not wait for them. A failed track does not appear, and the player shows no error for it.

The settings page generates the shim key in the browser from 16 random bytes of `crypto.getRandomValues`. It shows an error when that function does not exist.

No screen calls `/api/v1/subtitles/scan`.

## Failure handling and invariants

These statements must stay true:

- The files on disk decide which languages are available.
- The subtitle service releases its own database session before a provider search or a webhook. The auto-import follow-up breaks this rule for a second session. See the defects below.
- A subtitle failure never fails an import.
- The shim never changes the library. It can insert rows in `arr_id_map`.
- An arr client never receives HTML from a path below `/sonarr/api/` or `/radarr/api/`.

| Event | Result |
|---|---|
| A provider times out or returns an error | The other providers continue. The failure is in the log. |
| All providers fail | The route returns HTTP 200 with `count` set to 0. The response does not separate a failure from an empty result. |
| The process stops during a scan | The task runtime runs the task again. Finished languages are on disk, so the scan skips them. |
| The process stops after the file save and before the record insert | The file stays. The record is missing. The status is correct. |
| The disk write fails | The search logs the error and returns an empty list. |
| The operating system refuses a delete | The error reaches the route. The request fails. |
| Bazarr is not available | MiraMedia logs a warning and drops the webhook. The periodic sync of Bazarr finds the import later. |
| A shim file path does not resolve | The shim reports the item without a file. |

Log records of subliminal go to the `miramedia.subtitles.subliminal` logger. `miramedia/logging.py` drops the score lines and the normal "not found" lines.

## Security

- **Authorization.** Reads need an active user. Search, scan, and delete need a superuser. The shim uses only the shim key and gives full read access to the library, with absolute file paths.
- **Path safety.** The delete accepts only a file name from the current file list and refuses symbolic links. See the delete requirements above.
- **Downloaded content.** The ZIP decoder rejects an archive or a member above its limits. See "Decoder limits". Archive members never reach the disk under their own names.
- **Plugins.** A vendored plugin runs in the MiraMedia process. The project reviews each update and checks for drift each week.
- **Secrets.** `password`, `api_key`, and `shim_api_key` are secret settings. The settings API masks them. See [configuration](../configuration.md).
- **Outbound calls.** The Bazarr client and the providers `subdl` and `yifysubtitles` ignore the proxy environment variables. The `subsource` provider uses the Cloudflare session and its configured proxy.
- **Bazarr URL.** Only an administrator can set it.

The cross-domain rules are in [security](../security.md).

## Tests

| Topic | Files |
|---|---|
| Status and file name match | `tests/test_subtitle_matching.py`, `tests/test_episode_subtitle_video.py` |
| Delete restrictions | `tests/test_subtitle_deletion.py` |
| Missing-subtitle scan | `tests/test_bulk_subtitle_scan.py` |
| Decoder limits | `tests/test_subtitle_bounded_decode.py` |
| First-party providers | `tests/test_subtitle_providers.py`, `tests/test_subdl_provider.py` |
| Plugin adapter | `tests/test_subtitle_plugin_archive.py`, `tests/test_subtitle_plugin_bounds.py` |
| Vendored plugin check | `tests/test_check_vendored_plugins.py` |
| Arr IDs | `tests/test_arr_ids.py` |
| Shim key, redirects, and 404 | `tests/test_arr_shim_auth.py` |
| Failed-key limit of the shim | `tests/test_rate_limit.py` |
| Shim routes and payloads | `tests/test_arr_shim_sonarr.py`, `tests/test_arr_shim_radarr.py`, `tests/test_arr_shim_sonarr_schemas.py`, `tests/test_arr_shim_radarr_schemas.py`, `tests/test_arr_shim_paths.py` |
| Bazarr webhook | `tests/test_bazarr_client.py`, `tests/test_bazarr_notify.py` |
| Import follow-up | `tests/test_import_followup.py` |
| Stream route language check | `tests/test_streams_language_validation.py` |
| Browser logic | `web/src/lib/subtitle-search-batch.test.ts`, `web/src/lib/video-player-subtitles.test.ts` |

Test gaps:

- No test covers the full provider selection in `_download_subtitles_subliminal`, including the retry without the year.
- No test covers the sessions that the auto-import follow-up holds during a search.
- No test in the list covers a language segment such as `sdh` or `hi` in a file name.

## Known gaps

### Defects

- **Per-title languages have no effect.** `miramedia/subtitles/service.py` never reads `subtitle_languages` of a show or a movie. The settings sheets save the value, but status, search, and scan use the global list.
- **Flags become languages.** The file name pattern in `miramedia/subtitles/service.py` reads `Movie.en.sdh.srt` as the language `sdh` and `Movie.en.hi.srt` as `hi`. It does not match `Movie.en.forced.srt`, `Movie.en.2.srt`, or `Movie.pt-BR.srt`. The importer itself writes the `.sdh` and `.forced` names. The affected language stays missing, so the scan searches for it again.
- **Non-UTF-8 subtitles show wrong characters.** Native search keeps the original encoding. `_convert_srt_to_vtt` in `miramedia/streams/router.py` reads each file as UTF-8 and replaces invalid bytes.
- **The auto-import follow-up holds a connection.** `miramedia/imports/tasks.py` opens separate sessions for the subtitle records, the show service, and the movie service. The search in `miramedia/subtitles/service.py` releases only the first one. The session that read the episode or movie stays open during the provider search.
- **Some movies are not scanned.** The scan in `miramedia/subtitles/service.py` counts only `.mkv`, `.mp4`, `.avi`, and `.mov` movies as downloaded. The search itself accepts eight extensions.
- **The manual scan can overlap.** `/api/v1/subtitles/scan` does not use the `scan_subtitles` lock. It can run at the same time as the scheduled scan. The request also stays open for the whole scan.
- **The Sonarr shim reads the disk on the event loop.** `miramedia/subtitles/arr_shim/sonarr_service.py` resolves file paths in `_resolve_show_context` without a worker thread and before it releases the database session. `miramedia/subtitles/arr_shim/radarr_service.py` does the same for one movie. The movie list uses a worker thread.
- **Subsource scores too high.** `miramedia/subtitles/providers/subsource.py` reports a release group match for each result with a release name. It does not compare the group.
- **The episode dialog shows for all users.** `web/src/components/shows/show-tree-section.tsx` shows the subtitle button to users who are not superusers, and also when the feature is off. Their search gets HTTP 403, and the dialog shows a general error.
- **A refused delete looks successful.** The delete route returns HTTP 204 when it refuses a file. The page then shows "Subtitle deleted".
- **Records have no reader.** `subtitle_record` rows are written and never read by the application. A delete of the file keeps the row. A new download adds a second row. The `provider` column is always empty.
- **The shim 404 message is lost.** `miramedia/subtitles/arr_shim/fallback.py` sets a message that names the shim. The 404 handler in `miramedia/main.py` replaces it with "Not Found".

### Limits

- The status route hides a wrong ID and a database error. Both look like an item without subtitles.
- A movie with several video files gets subtitles for only one file. The status covers all files of the movie together.
- `arr_id_map` rows of deleted items stay in the table.
- The JSON 404 for a path below `/sonarr/` or `/radarr/` but outside the two API prefixes needs a frontend export without the static 404 page. The `Dockerfile` removes that page. With the page present, such a path returns it as HTML with HTTP 404.
- The search routes have no total time limit.
- `config.example.toml` has no sections for `opensubtitlescom`, `addic7ed`, `subdl`, `napiprojekt`, `subtis`, and `subtitulamos`.
- No document names `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY`.

### Conflicts between the docs and the code

- `web/content/docs/user-guide/managing-a-show.mdx` says that **Subtitle Languages** overrides the global list for a title. The code ignores the value.
- `web/content/docs/configuration/subtitles.mdx` shows an `api_key` for `opensubtitlescom`. The code ignores it and needs `username` and `password`.
- `web/content/docs/configuration/subtitles.mdx` tells the operator to enable `[subtitles.bazarr]` for the shim. The shim needs only `shim_api_key`. The `enabled` key controls the webhook.
- `web/content/docs/user-guide/playing-media.mdx` says that each fetched language appears as a track. A file with another stem, a flag, or a format that the browser cannot read does not work as a track.

### Not verified

- The live behavior of each subtitle site and of a current Bazarr version.
- Whether Subsource sends its files from a host below `subsource.net`. The provider refuses other hosts.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-SUB-01 | Update the six vendored plugins: `embeddedsubtitles`, `isubtitles`, `my_subs`, `subf2m`, `subtitlecat`, and `tvsubtitles`. Upstream has newer versions than the recorded commit `57b93e6`. Review the changes, copy the files unchanged, and update `UPSTREAM_COMMIT`. | Candidate | GitHub issue 65, "Vendored subtitle plugins differ from upstream" |
| FUT-SUB-02 | Accept a personal API token on the shim. The token must come only in the `X-Api-Key` header and must have the `library:read` scope. A token in the query string must be refused. The shared key for Bazarr must keep its current contract. Token expiry, revocation, and the default-deny scope check must apply. | Candidate | Design 568 (local plan) |
| FUT-SUB-03 | Test and document one more read-only client for the shim. The work starts only after one user request and one compatibility report for a current client version. FUT-SUB-02 must be complete first. | Candidate | Design 568 (local plan) |
| FUT-SUB-04 | Add the queue, wanted, and calendar endpoints to the shim when a tested client needs them. Each endpoint must be read-only and must show real local data. The shim must not get write endpoints. | Candidate | Design 568 (local plan) |
| FUT-SUB-05 | Apply an optional access rule for library titles to the subtitle routes. The default stays shared access for the household. The rule must cover direct access by ID and must not break the shim. The plan asks for a design first. | Candidate | Plan 513 (local plan) |
| FUT-SUB-06 | Use the per-title `subtitle_languages` value in status, search, and scan. Fall back to the global list when the value is empty. | Proposal | Gap in `miramedia/subtitles/service.py` |
| FUT-SUB-07 | Use one parser for subtitle file names in the file list, the importer, and the stream routes. It must separate the language, the region, the flag, and the number. | Proposal | Gap in `miramedia/subtitles/service.py` |

Design 568 fixes these limits for all shim work:

- The shim is not a full replacement for Sonarr or Radarr.
- The shim stays out of OpenAPI, and its package stays in `miramedia/subtitles/arr_shim/` until a second tested client exists.
- The design does not authorize the follow-up work.

## Open questions

- Which client is the first candidate after Bazarr? The design names no choice.
- Is an unpaged list of the full library acceptable for a client that polls often? The design recommends a measurement first.
- Must `subtitle_record` stay? The application writes it and does not read it.
- Must the shim depend on `[subtitles.bazarr] enabled`, as the docs suggest?
