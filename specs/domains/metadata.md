# Metadata

| | |
|---|---|
| Status | Shipped. The native provider is on by default. TMDB and TVDB are off by default. |
| Code | `miramedia/metadata/`, `miramedia/recommended_discovery_cache.py`, `web/src/components/add-media-search.tsx`, `web/src/components/add-media-card.tsx` |
| API prefix | None. The show and movie routes call this domain. |
| Baseline | Version 1.2.0 |

## Purpose

The metadata domain gets titles, seasons, episodes, ratings, genres, cast, and posters from external providers. It gives the user search results and recommendations for titles to add. It gives the library one common shape for shows and movies, whichever provider supplied the data. It works without an API key.

## Scope and ownership

This domain owns:

- The provider interface and the three providers (`miramedia/metadata/backends/`).
- Provider selection and provider order (`miramedia/metadata/dependencies.py`).
- The metadata cache (`miramedia/metadata/cache.py`).
- The recommendation cache (`miramedia/recommended_discovery_cache.py`).
- Date, time, and poster helpers (`miramedia/metadata/utils.py`).
- The `[metadata]` settings (`miramedia/metadata/config.py`).

This domain does not own:

- The library rows and the refresh flow. See [library](library.md).
- The scheduler and the task lanes. See [background jobs](../background-jobs.md).
- The scan that matches folders to provider results. See [imports](imports.md).
- The use of IMDb IDs in requests. See [requests](requests.md).
- The poster delivery route `/api/v1/static/image/{filename}`. See [API](../api.md).
- The settings screen logic and the integration test route. See [configuration](../configuration.md).

## Concepts

| Term | Meaning |
|---|---|
| Provider | A class that implements `AbstractMetadataProvider`. The names are `native`, `tmdb`, and `tvdb`. |
| Native provider | The provider that needs no key. It uses two sources, Cinemeta and TVmaze. |
| Source | A site that the native provider calls. Cinemeta covers movies and shows. TVmaze covers shows. |
| External ID | The ID of a title at its provider. It is an IMDb ID for `native` and a number for `tmdb` and `tvdb`. |
| IMDb ID | An ID that starts with `tt`. It links the same title across providers. |
| Discovery | A provider search with a query, or a request for popular titles without a query. |
| Recommended | The discovery result without a query. |
| Alternative titles | Other names of a show. The torrent search uses them. |
| Namespace | A digest of the full `[metadata]` settings. It separates cache entries of different settings. |
| Forced refresh | A scope that skips cache reads. The manual refresh of one title uses it. |

## Data model

This domain owns no database table. Providers return the `Show` and `Movie` schemas of the library. The library stores the fields. See [library](library.md) for the full tables.

Search results use `MetaDataProviderSearchResult` (`miramedia/metadata/schemas.py`):

| Field | Type | Meaning |
|---|---|---|
| `name` | string | Display name. |
| `external_id` | string | ID at the provider. |
| `metadata_provider` | string | Provider name. |
| `imdb_id` | string or null | Set by the native provider. Null in TMDB and TVDB results. |
| `year` | integer or null | First year. |
| `overview` | string or null | Summary. |
| `poster_path` | string or null | Absolute URL at the provider. |
| `vote_average` | number or null | Rating from 0 to 10. TVDB gives none. |
| `original_language` | string or null | A code from TMDB, or a language name from TVmaze. |
| `added` | boolean | True when the library has the title. |
| `id` | UUID or null | Library ID when `added` is true. |
| `genres`, `cast` | list or null | No provider fills these fields in search results. |

These library columns belong to the exchange between the two domains:

| Column (`show` and `movie`) | Meaning |
|---|---|
| `external_id`, `metadata_provider` | The original provider identity. The pair is unique. |
| `imdb_id` | The cross-provider ID. |
| `last_metadata_check` | Time of the last scheduled attempt, success or failure. |
| `metadata_failure_backoff_until` | The scheduled refresh skips the row until this time. |

## Behavior

### Provider selection

`_PROVIDER_ORDER` in `miramedia/metadata/dependencies.py` is the order for discovery and search: `tmdb`, then `tvdb`, then `native`. A refresh uses the provider of the title first (REQ-META-081). The native provider then prefers Cinemeta and uses TVmaze only as a fallback for shows.

| Media | Order |
|---|---|
| Movies | TMDB, TVDB, Cinemeta |
| Shows | TMDB, TVDB, Cinemeta, TVmaze |

| ID | Requirement |
|---|---|
| REQ-META-001 | The service must offer `tmdb` only when `[metadata.tmdb] enabled` is true and the key is not empty. |
| REQ-META-002 | The service must offer `tvdb` only when `[metadata.tvdb] enabled` is true and the key is not empty. |
| REQ-META-003 | The service must offer `native` when at least one of its two sources is enabled. |
| REQ-META-004 | `get_metadata_provider` must raise HTTP 400 with a reason when the named provider is off, has no key, or does not exist. Exception: a failed TVDB login raises `TvdbError`, not HTTP 400. |
| REQ-META-005 | `resolve_metadata_provider` must try the original provider first and then the `native` provider. It must return nothing when neither is available. It must not give a TMDB title to TVDB, or a TVDB title to TMDB, because the external ID belongs to one provider. |
| REQ-META-006 | `get_all_enabled_providers` must skip a provider that raises any error during construction. |
| REQ-META-007 | Each provider instance must copy the metadata settings when it is constructed. |

### Search and recommended titles

1. The route calls `discover_shows` or `discover_movies` in the library service.
2. The service asks each available provider in order, each in a worker thread.
3. The service stops at the first provider that returns results.
4. The service marks the titles that the library already has.

The match uses the IMDb ID first, then the external ID with the provider name. TMDB and TVDB results have no IMDb ID. When the library has rows from the native provider, the service asks the provider for the IMDb ID of each unmatched result. TMDB answers with one extra call per title. TVDB does not implement this lookup.

| ID | Requirement |
|---|---|
| REQ-META-010 | Discovery must return the results of the first provider that has results. It must not merge providers. |
| REQ-META-011 | Discovery must continue with the next provider after `MetadataProviderUnavailableError` or an empty result. |
| REQ-META-012 | Discovery must raise `MetadataProviderUnavailableError` (HTTP 503) only when providers exist and none was reachable. |
| REQ-META-013 | Discovery must return an empty list when no provider is enabled. |
| REQ-META-014 | The service must compute `added` and `id` from the database for each response, also for cached results. Exception: a cached recommendation keeps its old `id` when its title is no longer in the library. Its `added` value is then false. |
| REQ-META-015 | A TMDB search with a query must read up to 5 result pages and stop at the first empty page. |
| REQ-META-016 | A TMDB request without a query must return the daily trending list. |
| REQ-META-017 | A TVDB movie search must read only the first 20 results and keep only the type `movie`. |
| REQ-META-018 | A TVDB request without a query must use the first 20 rows of the TVDB series or movie list. For shows it must then keep only rows with the type `series`. |
| REQ-META-019 | The native show search with a query must ask Cinemeta first. It must ask TVmaze when Cinemeta is off, has no result, or fails. It must not call a source that is off. A request for popular shows uses only Cinemeta. |
| REQ-META-020 | The native show search must return an empty list when Cinemeta answered with no result and TVmaze is unreachable. |
| REQ-META-021 | The native provider must drop TVmaze results that have no IMDb ID. |
| REQ-META-022 | The native provider must drop Cinemeta results without a `tt` ID or without a poster. |
| REQ-META-023 | Popular shows from Cinemeta must exclude the genres Reality-TV, Talk-Show, Game-Show, and News. |

### Recommendation cache

`RecommendedDiscoveryCache` keeps the discovery result of each `skip` value. Shows and movies have separate caches.

| ID | Requirement |
|---|---|
| REQ-META-030 | The recommendation cache must keep an entry for 3600 seconds. |
| REQ-META-031 | Each recommendation cache must hold at most 8 pages. |
| REQ-META-032 | Requests for the same page at the same time must share one provider call. |
| REQ-META-033 | A cancelled waiter must not cancel the shared provider call. |
| REQ-META-034 | A failed provider call must not create a cache entry. |
| REQ-META-035 | A successful response of the recommended routes must have `Cache-Control: private, no-store`. An error response does not have this header. |
| REQ-META-036 | The recommended routes must release the database session before they ask the cache. |

### Title details

`get_show_metadata` and `get_movie_metadata` return a full `Show` or `Movie`.

| Field | TMDB | TVDB | Cinemeta | TVmaze |
|---|---|---|---|---|
| Seasons and episodes | One call per season | One call per season, aired order only | One call for all | One call per season plus one for specials |
| Specials | As TMDB lists them | As TVDB lists them | Season 0 | Built as season 0, sorted by date, numbered from 1 |
| Episode overview | No | No | Yes | No |
| Air date | Yes | Yes | Yes | Yes |
| Air time | No | No | Yes | Yes |
| Rating | Yes | No | IMDb rating | Yes |
| Content rating | US first, then the first entry for shows. US only for movies. | No | No | No |
| Runtime (movies) | Yes | No | Yes | Not applicable |
| Cast | First 10 | All characters | All | First 10 |
| Ended flag | `Ended` or `Canceled` | Always false | `Ended` | `Ended` |

| ID | Requirement |
|---|---|
| REQ-META-040 | The native provider must accept only an external ID that starts with `tt`. For shows it must also accept the legacy form `tvmaze:<id>`. |
| REQ-META-041 | For an IMDb ID, the native show lookup must build the show from Cinemeta. It must build the show from TVmaze only when Cinemeta is off, fails, or has no name. For the legacy form `tvmaze:<id>` it must use TVmaze directly. |
| REQ-META-042 | The native show lookup must raise an error when no source knows the IMDb ID. |
| REQ-META-043 | The TVDB provider must import only seasons with type ID 1, the aired order. |
| REQ-META-044 | The TMDB provider must continue without content rating, cast, or alternative titles when those calls fail. |
| REQ-META-045 | The TMDB provider must fail the lookup when the title, a season, or the external ID call fails. |
| REQ-META-046 | The service must convert an air datetime with a zone to the configured timezone before it takes the date and the time. Exception: the TVmaze date comes from the separate `airdate` field without a conversion. Only the TVmaze time is converted. |
| REQ-META-047 | `parse_iso_date` and `parse_iso_time` must return null for a bad or missing value. A datetime with a zone at the limit of the supported date range raises an error instead. See Known gaps. The TMDB year does not use these functions. An empty TMDB date gives no year. A missing date field, or a date that does not start with a number, fails the TMDB lookup. |

### Alternative titles

Only shows have alternative titles. TMDB and TVmaze entries count when the country is US, GB, or the country of the show. A TVmaze entry with no country also counts. TVDB entries count when the language is English or the original language. Cinemeta has no alternative titles, so the native provider asks TVmaze for them.

| ID | Requirement |
|---|---|
| REQ-META-050 | The provider must clean the list with `clean_alternative_titles`, which keeps at most 20 titles. |
| REQ-META-051 | A failed lookup in TMDB or TVmaze must return null, and the library must keep the stored titles. |
| REQ-META-052 | A failed TVmaze title lookup must not fail a show that Cinemeta supplied. |

### ID mapping

| ID | Requirement |
|---|---|
| REQ-META-060 | The TMDB provider must read the IMDb ID from the `external_ids` call. |
| REQ-META-061 | The TVDB provider must read the IMDb ID from the `remoteIds` entry with type 2. |
| REQ-META-062 | The TMDB provider must resolve an IMDb ID to a title with the TMDB find endpoint. |
| REQ-META-063 | The TVDB provider must resolve an IMDb ID with a TVDB search and use the first result. |
| REQ-META-064 | The library must reuse an existing row when a new title has the same IMDb ID. |
| REQ-META-065 | A refresh with a fallback provider must not change the stored external ID. |
| REQ-META-128 | The native provider must raise a "not found" error for a movie that Cinemeta does not know. A refresh must keep the stored data and record a failure, and an add must not create a title with the name "Unknown". |

### Movie lookup by IMDb ID

`/api/v1/movies/lookup/{imdb_id}` gives the overview, rating, and year of a movie before the user adds it. Only the native provider implements it (`enrich_movie_result`).

| ID | Requirement |
|---|---|
| REQ-META-070 | The lookup must return a body with null fields when the provider has no data, fails during the lookup, or has no lookup support. Exception: a provider that is off or has no key gives HTTP 400. |

### Posters

The service downloads one poster per title into `[misc] image_directory`. The file name is the library ID with the suffix `.jpg`. The service then writes `.avif` and `.webp` copies with quality 50.

| Provider | Poster source |
|---|---|
| TMDB | The original size of `poster_path`, in the chosen language. Search results use the `w500` size. |
| TVDB | The `image` field of the title. |
| Native, shows | The Metahub image of the IMDb ID. |
| Native, movies | The `poster` field from Cinemeta. |

The first delivery of a small size creates a variant in the `.variants` folder. See [API](../api.md) for the route. `cleanup_poster_variants_task` removes orphan variants and keeps the folder at 512 MiB or less.

| ID | Requirement |
|---|---|
| REQ-META-080 | The download must accept only `http` and `https` URLs. |
| REQ-META-081 | The download must reject a host that resolves to a private, loopback, link-local, or site-local address. An IPv6 form of an IPv4 address must follow the rule of that IPv4 address. Each address of the host must pass, and the download must connect only to an address that passed. |
| REQ-META-082 | The download must check each redirect target with the same rules and follow at most 5 redirects. |
| REQ-META-083 | The download must stop at 50 MiB, from the `Content-Length` header or from the received bytes. |
| REQ-META-084 | The download must use a connection timeout of 10 seconds and a total limit of 120 seconds. |
| REQ-META-085 | The service must write the image and its two copies to temporary files and must replace the stored files only after a successful decode and conversion, the `.jpg` last. A failed download or decode must keep the old poster. The three replacements are separate steps. |
| REQ-META-086 | A failed poster download must not fail the add or the refresh of a title. It must log one warning without the URL. |
| REQ-META-087 | A movie refresh must download the poster only when the `.jpg` file is missing. A show refresh must also download it when a new season appears. |
| REQ-META-127 | A poster download must remove its temporary files. It must also remove temporary files that are older than 3,600 seconds. |

The pixel limit is set to 64,000,000 in Pillow. Pillow raises its bomb error above twice this value. Between the two values it only warns.

### Metadata cache

`cached` wraps provider methods. The key is the namespace, the arguments, and the sorted keyword arguments. The cache is in the memory of one process.

| Cached calls | Lifetime |
|---|---|
| Title details and lookups by IMDb ID | `MIRAMEDIA_METADATA_CACHE_TTL_SECONDS`, default 86400 |
| TMDB external ID to IMDb ID | 86400 seconds |
| Search and popular titles | 3600 seconds |

| ID | Requirement |
|---|---|
| REQ-META-090 | Each cached method must hold at most `MIRAMEDIA_METADATA_CACHE_MAXSIZE` entries, default 1024. |
| REQ-META-091 | The cache must not store an empty result, a null result, or an error. |
| REQ-META-092 | A change of any effective `[metadata]` value must clear all metadata caches. |
| REQ-META-093 | A change of other settings must not clear the metadata caches. |
| REQ-META-094 | A call that started before a clear must not store its late result. |
| REQ-META-095 | A forced refresh must skip cache reads and drop the old entry. |
| REQ-META-096 | An older call must not overwrite the result of a later forced refresh. |
| REQ-META-097 | A worker that finishes after its forced refresh scope closed must not store a result. |
| REQ-META-098 | Two provider instances with equal settings must share cache entries. |
| REQ-META-099 | The cache must count hits, misses, and stores per method for `/api/v1/health/details`. |

### Rate limits and timeouts

| Target | Timeout | Retry | Rate limit |
|---|---|---|---|
| TVmaze | 60 seconds | 2 retries with backoff factor 0.5, also on HTTP 502, 503, and 504 | 20 requests in 10 seconds per provider instance |
| Cinemeta | 60 seconds | Same as TVmaze | None |
| TMDB | None, unless `TMDB_REQUESTS_TIMEOUT` is set | None | None |
| TVDB | 30 seconds, connect 10 seconds | None | None |
| Poster hosts | 60 seconds | None | None |

The 60 second timeouts apply to the connection and to each read. A poster download has its own limits (REQ-META-084).

The native provider uses one shared HTTP session that prefers IPv4. Shutdown closes this session.

| ID | Requirement |
|---|---|
| REQ-META-100 | The TVmaze limiter must delay a request when the last 20 requests of the instance fall in the 10 second window. |
| REQ-META-101 | Native provider HTTP calls must use IPv4. |
| REQ-META-102 | A TVDB client must log in when it is constructed and send the token as a bearer header. |

### Language handling

`[metadata.tmdb]` controls the TMDB language. The service uses the original language when it is in `primary_languages`. It uses `default_language` in all other cases. Without a language hint, the service makes one extra call to find the original language. For search results in a primary language, the service shows the original name and leaves the overview empty. TVDB, Cinemeta, and TVmaze ignore the language argument.

| ID | Requirement |
|---|---|
| REQ-META-110 | TMDB details and posters must use the original language only when `primary_languages` contains it. The provider uses the language hint of the caller as the original language and does not compare it with TMDB. |
| REQ-META-111 | TMDB search and trending calls must use `default_language`. |

### Refresh

The library owns the refresh flow. See [library](library.md). This table states the rules that depend on this domain.

| ID | Requirement |
|---|---|
| REQ-META-120 | The scheduled refresh must select rows that have no last check or a last check older than `check_interval_hours`. It must skip rows with an active failure backoff. |
| REQ-META-121 | The scheduled refresh must load IDs in batches of 200 and process each ID at most once per run. |
| REQ-META-122 | A failed scheduled refresh must set the backoff to now plus `failure_backoff_hours`, with a minimum of 1 hour. A failed manual refresh does not set it. |
| REQ-META-123 | The scheduled refresh must use the metadata cache. |
| REQ-META-124 | The manual refresh must use a forced refresh. |
| REQ-META-125 | When the original provider is not available, the manual refresh must try the stored IMDb ID on each enabled provider, then a search for the name. A search result must have the same name, without regard to case. It must have the same year when both years are known. When no provider has a match, the refresh must give HTTP 400. |
| REQ-META-126 | When the scheduled refresh falls back to `native`, it must use the IMDb ID. Without an IMDb ID it must record a failure. |

## API

This domain has no routes of its own. These library routes use it. [Library](library.md) owns the full contract.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/shows/search` | user | Search shows with `query`. |
| GET | `/api/v1/movies/search` | user | Search movies with `query`. |
| GET | `/api/v1/shows/recommended` | user | Popular shows with `skip`. |
| GET | `/api/v1/movies/recommended` | user | Popular movies with `skip`. |
| GET | `/api/v1/movies/lookup/{imdb_id}` | user | Extra data for one IMDb ID. Optional `metadata_provider`, default `native`. |
| POST | `/api/v1/shows` | `require_can_add_media` | Add a show with `show_id`, `metadata_provider`, and `language`. |
| POST | `/api/v1/movies` | `require_can_add_media` | Add a movie with `movie_id`, `metadata_provider`, and `language`. |
| POST | `/api/v1/shows/{show_id}/metadata` | superuser | Refresh one show now. |
| POST | `/api/v1/movies/{movie_id}/metadata` | superuser | Refresh one movie now. |

`POST /api/v1/system/settings/integrations/{integration}/test` accepts `tmdb` and `tvdb`. It checks a key without a save. See [configuration](../configuration.md).

## Background tasks

The tasks run from `miramedia/scheduler.py`. [Library](library.md) owns the first four and [background jobs](../background-jobs.md) owns the catalog.

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `update_all_movies_metadata_task` | `background` | `0 0 * * 1` | Refresh movies that are due, then start automatic download. | A finished row has a new `last_metadata_check`, so the next run skips it. |
| `update_all_shows_metadata_task` | `background` | `0 0 * * 1` | Refresh shows that are due, then start automatic download. | Same as movies. |
| `add_show_task` | `interactive` | On demand | Get details, store the show, and get the poster. | A title with the same IMDb ID or external identity is not stored twice. |
| `add_movie_task` | `interactive` | On demand | Get details, store the movie, and get the poster. | Same as shows. |
| `cleanup_poster_variants_task` | `background` | `30 3 * * *` | Remove orphan and excess poster variants. | It deletes only files that the image route can create again. |

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[metadata] desired_languages` | `["en"]` | No current effect. See Known gaps. |
| `[metadata] check_interval_hours` | `24` | Minimum age of the last check before the weekly refresh includes a title. |
| `[metadata] failure_backoff_hours` | `6` | Time to skip a title after a failed scheduled refresh. |
| `[metadata.native] enabled` | Not a stored key | Legacy form. The config model copies it to both source flags. |
| `[metadata.native.tvmaze] enabled` | `true` | Allow TVmaze calls. |
| `[metadata.native.cinemeta] enabled` | `true` | Allow Cinemeta calls. |
| `[metadata.tmdb] enabled` | `false` | Offer TMDB. |
| `[metadata.tmdb] api_key` | Empty | TMDB key. |
| `[metadata.tmdb] primary_languages` | `[]` | ISO 639-1 codes of languages to keep in the original form. |
| `[metadata.tmdb] default_language` | `en` | Language of all other TMDB data. |
| `[metadata.tvdb] enabled` | `false` | Offer TVDB. |
| `[metadata.tvdb] api_key` | Empty | TVDB key. |

| Environment variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_METADATA_CACHE_TTL_SECONDS` | `86400` | Lifetime of cached details. |
| `MIRAMEDIA_METADATA_CACHE_MAXSIZE` | `1024` | Entries per cached method. |

The process reads both variables at import. A change needs a restart. The `[metadata]` keys can change at run time in Settings.

## User interface

| Route | Component | What the user can do |
|---|---|---|
| `/dashboard` | `web/src/components/recommended-media-carousel.tsx` | See 5 recommended shows and 5 recommended movies. |
| `/dashboard/shows/add`, `/dashboard/movies/add` | `web/src/components/add-media-search.tsx`, `web/src/components/add-media-card.tsx` | Browse popular titles, search, add, request, or view a title. |
| `/dashboard/system/settings` | `web/src/app/(dashboard)/dashboard/system/settings/tabs/metadata-tab.tsx` | Change providers, languages, and the check interval. Test TMDB and TVDB keys. |

The search box shows at most 8 suggestions (`web/src/lib/media-search.ts`). A provider failure shows an error with **Retry** or "Search unavailable". It does not look like an empty result. A movie card without a rating and an overview calls the lookup route. The settings tab has no field for `failure_backoff_hours`.

## Failure handling and invariants

- An unreachable provider gives HTTP 503 with the text "The metadata provider is currently unreachable."
- `is_provider_unreachable` treats every `requests` exception, `OSError`, and `TimeoutError` as unreachable. This includes HTTP 4xx answers from TMDB, TVmaze, and Cinemeta.
- A required TMDB call that fails sends one notification with the title "TMDB API Error". A delivery failure does not hide the first error.
- Provider calls run in worker threads. The refresh code calls `release_session_before_external_io` before each data request, so no transaction stays open during the request. The search routes, the "added" check, and the TVDB login of the scheduled refresh do not follow this rule yet. See Known gaps.
- One failed title does not stop the scheduled refresh of the other titles.
- The original provider identity of a title stays the same when a fallback provider supplies data.

## Security

- All search and lookup routes need a verified user. Refresh needs a superuser.
- The poster download has rules against requests to private addresses. See REQ-META-080 to REQ-META-083. See [security](../security.md).
- TMDB receives its key as a URL parameter. Log lines and notifications contain only the error class and the HTTP status, not the URL (`_safe_exception_label`).
- The TVDB client leaves the key out of its error text.
- The cache namespace digest includes the keys. The code must not log the digest.
- The settings API masks both keys. See [configuration](../configuration.md).

## Tests

| Topic | Files |
|---|---|
| Field mapping, ratings, titles | `tests/test_metadata_mapping.py`, `tests/test_indexer_alternative_titles.py`, `tests/test_parse_iso_date.py` |
| Metadata cache | `tests/test_metadata_cache_refresh.py`, `tests/test_metadata_cache_threading.py` |
| Recommendation cache | `tests/test_recommended_cache.py`, `tests/test_recommended_session_release.py` |
| TMDB errors | `tests/test_metadata_error_redaction.py`, `tests/test_tmdb_error_notifications.py` |
| TVDB client and call counts | `tests/test_tvdb_client.py`, `tests/test_tvdb_fanout.py` |
| Posters | `tests/test_poster_download.py`, `tests/test_poster_variant_eviction.py`, `tests/test_poster_variant_lock.py`, `tests/test_poster_variant_offload.py` |
| Refresh | `tests/test_media_service_metadata.py`, `tests/test_show_metadata_refresh.py`, `tests/test_update_show_metadata_reconcile.py` |
| Library flags | `tests/test_added_status_annotation.py` |
| Search screen | `web/src/components/add-media-search.test.tsx`, `web/src/components/media-search-input.test.tsx` |

The tests listed here do not cover a TVDB login failure during discovery, the TVmaze limiter across instances, or an empty Cinemeta movie answer.

## Known gaps

Conflicts between the docs and the code:

- `web/content/docs/configuration/metadata.mdx` lists `desired_languages` and does not say that it has no effect. The Settings tab calls it a language filter. The native provider stores the value, but no code calls the filter `_tvmaze_language_matches`.
- The same page says that `check_interval_hours` sets how often metadata is refreshed. The refresh task runs only on Monday at 00:00. The value only filters the rows of that run.
- The same page and the Settings tab describe Cinemeta as a movie and trending source and TVmaze as the show source. The code uses Cinemeta first for shows too.

Defects:

- `miramedia/metadata/dependencies.py` (`get_discovery_providers`) catches only `HTTPException`. A TVDB login failure raises `TvdbError`, so discovery fails instead of moving to the next provider.
- `miramedia/metadata/backends/tvdb_client.py` turns transport errors into `ValueError`. `is_provider_unreachable` does not recognize this type, so a TVDB outage does not give HTTP 503 and does not start the fallback.
- `miramedia/metadata/backends/tvdb.py` logs in on each construction. The async discovery code constructs providers on the event loop, so the login blocks the loop. The "added" check constructs one provider per unmatched result when the library has native rows. No caller closes the client.
- `miramedia/metadata/backends/tvdb.py` returns success and logs success when the poster download fails.
- `miramedia/metadata/backends/tvdb.py` always returns `ended` as false and stores the text "Overviews are not supported with TVDB" as the movie overview.
- `miramedia/metadata/backends/native.py` keeps the TVmaze limiter on the instance. Each request can construct a new instance, so the limit does not hold for the process.
- `miramedia/metadata/backends/native.py` (`_ipv4_session`) changes a global function in `urllib3`. All later `urllib3` connections in the process use IPv4, not only the native provider.
- `miramedia/metadata/backends/tmdb.py` sets no HTTP timeout. A stalled TMDB connection can hold a worker thread without a limit.
- `miramedia/recommended_discovery_cache.py` stores an empty result for one hour. A change of `[metadata]` does not clear this cache.
- `miramedia/media_service.py` (`_assign_search_result_id`) does not clear an old ID. The recommendation cache stores results that already have an `id`. After a user deletes the title, the result has `added` false and the ID of the deleted title for up to one hour.
- `miramedia/metadata/backends/native.py` (`_build_show_from_tvmaze`) takes the date from `airdate` and the time from the converted `airstamp`. The date and the time of one episode can belong to different days when the configured timezone is not the timezone of the channel.
- `miramedia/movies/router.py` and `miramedia/shows/router.py` do not release the session before a search with a query. The recommended routes do.
- `miramedia/media_service.py` (`_bridge_native_added_status`) asks the provider for IMDb IDs after a database read and does not release the session first. This affects the search routes and the recommended routes when the library has native rows.
- `miramedia/media_service.py` (`_try_update_media_metadata_id_impl`) reads the title and then constructs the provider without a session release. The TVDB login runs with the transaction open.
- `miramedia/metadata/utils.py` (`parse_iso_date`, `parse_iso_time`) does not catch `OverflowError`. The value `0001-01-01T00:00:00Z` raises it when the configured timezone is behind UTC, and the title lookup fails.
- `miramedia/media_service.py` does not treat `MetadataProviderUnavailableError` as an unreachable provider in the scheduled refresh. A TMDB outage gives a full traceback and the reason "unexpected failure". The backoff still applies.

Limits:

- TMDB and TVDB ignore `skip` for popular titles. The browser removes repeated titles, but it can request more pages with the same content.
- The caches are per process. Other workers keep their own entries.
- `last_metadata_check` has no index. No measurement of the effect is recorded.
- A forced refresh of a movie through the IMDb fallback has no rating from the native provider, so it clears the stored rating.

Not verified:

- Whether TVDB list rows contain the `type` field that the popular shows filter needs. Without it, the list is empty and the next provider answers.
- Whether the TVDB `image` field always contains an absolute URL. The poster download needs one.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-META-01 | Add an index for `last_metadata_check` on shows and movies. The intent is faster selection of due rows in large libraries. Measure a large library first. | Candidate | Plan 489 (local plan) |
| FUT-META-02 | Refresh stored titles from Seerr when a title is renamed at the provider. The current code reuses the stored title until the title identity changes. [Requests](requests.md) owns the behavior. | Candidate | Plan 586 (local plan) |
| FUT-META-03 | Page recommendations the same way for all providers. The discovery hub in Design 312 needs this. [Requests](requests.md) owns the hub. | Candidate | Design 312 (local plan) |
| FUT-META-04 | Make TVDB failures follow the same fallback and HTTP 503 rules as the other providers, and reuse one TVDB login. | Proposal | Known gaps |

Open questions:

- Must `desired_languages` filter results, or must the setting go away?
- Must the refresh run more often than weekly, so that `check_interval_hours` has the meaning that the docs give it?
- How must recommendations page when the first provider has no page parameter?
