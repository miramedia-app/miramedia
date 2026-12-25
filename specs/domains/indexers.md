# Indexers

| | |
|---|---|
| Status | Implemented, with gaps |
| Code | `miramedia/indexers/`, `miramedia/cloudflare/` |
| API prefix | `/api/v1/indexers` |
| Baseline | Version 1.2.0 |

## Purpose

This domain finds releases. It searches the configured sources, puts the results in one form, removes duplicates, and gives each result a score. It also owns the list of native sites, the mirrors of each site, and the Cloudflare bypass that some sites need.

## Scope and ownership

This domain owns:

- The search backends: native, Prowlarr, Jackett, and custom Torznab.
- The native site classes in `miramedia/indexers/sites/`.
- The `indexer_site` and `indexer_query_result` tables.
- Mirror rules, mirror failover, and site seeding.
- The scoring rules, the relevance rules, and the score calculation.
- The Cloudflare solver, its session cache, and its circuit breaker.

This domain does not own:

- The search routes, the search stream, the acquisition explanation route, and the download of a result. See [downloads](downloads.md).
- Release feeds, which reuse the scoring and relevance rules. See [feeds](feeds.md).
- The preferred quality and codec of a movie or a show. See [library](library.md).
- Subtitle providers, which reuse the Cloudflare session. See [subtitles](subtitles.md).
- The rules for settings storage and overrides. See [configuration](../configuration.md).
- The source hash of a torrent or an imported file. This module does not store a source hash. A native site puts the info hash in the magnet link, and the [downloads](downloads.md) domain reads it from there.

## Concepts

| Term | Meaning |
|---|---|
| Backend | One search provider in the fan-out: `native`, `prowlarr`, or `jackett`. |
| Site | One row of `indexer_site`. A site is a native tracker or a custom Torznab endpoint. |
| Native site | A site with a Python class in `miramedia/indexers/sites/`. |
| Preloaded site | A site that the app creates at startup. Its `is_preloaded` value is true. |
| Mirror | One address of a site: `url`, `enabled`, and `source`. |
| Active URL | The `url` value of the site row. The search tries it first. |
| Seeded mirror | A mirror that comes from the site class. Its source is `seeded`. |
| User mirror | A mirror that an administrator added. Its source is `user`. |
| Query variant | One search text that the app makes from the name or an alias of a title. |
| Result | One release that a source returned (`IndexerQueryResult`). |
| Quality option | A named keyword group for resolution, with a score modifier. |
| Codec option | A named keyword group for video codec, with a score modifier. |
| Rule set | A named list of rules and the libraries that use the rules. |
| Challenge | A Cloudflare page that asks the client to prove that it is a browser. |
| Solver | The component that clears a challenge. |
| Clearance | The cookies and the user agent that a solved challenge gives. |

## Data model

### Table `indexer_site`

Code: `miramedia/indexers/models.py` (`IndexerSite`).

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | uuid | none | Primary key. A preloaded site has a fixed ID that comes from its name. |
| `name` | text | none | Not unique in the database. The native backend uses it to find the site class. |
| `site_type` | varchar(20) | `torznab` | `native` or `torznab`. The API does not validate the value. |
| `url` | text | none | The active URL. |
| `available_urls` | text[] | empty list | Derived. It holds the enabled mirror URLs in order. |
| `mirrors` | JSONB | `[]` | List of `{url, enabled, source}`. This is the source of truth. |
| `api_key` | text | empty | Used only for Torznab sites. |
| `supports_tv` | boolean | true | See the known gaps for native sites. |
| `supports_movies` | boolean | true | See the known gaps for native sites. |
| `categories_tv` | text | `5000` | Torznab category for TV. |
| `categories_movies` | text | `2000` | Torznab category for movies. |
| `cloudflare_protected` | boolean | false | The site needs the Cloudflare flow. |
| `enabled` | boolean | true | The search uses only enabled sites. |
| `is_preloaded` | boolean | false | A preloaded site cannot be deleted. |
| `priority` | integer | 100 | A lower number starts first. |
| `last_success_at` | timestamptz | null | Last search with results, or last successful test. |
| `last_test_status` | varchar(20) | null | `ok` or `error`. |
| `last_test_at` | timestamptz | null | Time of the last test. |
| `created_at` | timestamptz | now | |
| `updated_at` | timestamptz | now | |

### States of `last_test_status`

| State | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| null | No test ran. | `ok`, `error` | Site creation |
| `ok` | The last test reached the site. | `ok`, `error` | Site test |
| `error` | The last test failed. | `ok`, `error` | Site test |

### Values of the mirror `source` field

| State | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| `seeded` | The site class has this URL. | `user` | Startup seeding, when the code no longer has the URL |
| `user` | An administrator added the URL, or the code dropped it. | `seeded` | Startup seeding, when the code adds the same URL |

### Table `indexer_query_result`

Code: `miramedia/indexers/models.py` (`IndexerQueryResult`).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | Primary key. The download request refers to it. |
| `title` | text | Release title. |
| `download_url` | text | Magnet link or HTTP link. The API never returns it. |
| `seeders` | integer, null | Null means that the source gives no count. |
| `flags` | text[] | For example `freeleech`. |
| `quality` | enum | `uhd`, `fullhd`, `hd`, `sd`, or `unknown`. |
| `season` | integer[] | Season numbers from the title. |
| `episode` | integer[] | Episode numbers from the title. Empty means a pack. |
| `size` | bigint | Bytes. |
| `usenet` | boolean | True for a usenet result. |
| `age` | integer | See the known gaps for the unit. |
| `score` | integer | Default 0. |
| `indexer` | text, null | Name of the source. |
| `created_at` | timestamptz | Default is the insert time. The purge task uses it. |

Indexes are `ix_indexer_query_result_created_at` and `idx_indexer_query_result_score_seeders`. The second index sorts by score, then by seeders with null last.

The table has no foreign key to a movie, a show, or a site.

### Migrations

- `alembic/versions/3ae9e0afdc49_initial_schema.py` creates both tables.
- `alembic/versions/v0w1x2y3z4a5_add_indexer_mirrors.py` adds `mirrors` and fills it from `available_urls`.
- `alembic/versions/f5a6b7c8d9e0_nullable_indexer_query_result_seeders.py` lets `seeders` be null.

## Behavior

### Backends

| Backend | Source | Search units | Enabled by |
|---|---|---|---|
| `native` | Enabled rows of `indexer_site` | One worker for each site | `[indexers.native] enabled` |
| `prowlarr` | A Prowlarr server | One Newznab request for each indexer | `[indexers.prowlarr] enabled` |
| `jackett` | A Jackett server | Each name in `indexers` | `[indexers.jackett] enabled` |

Custom Torznab is not a separate backend. A custom Torznab endpoint is an `indexer_site` row with `site_type` `torznab`, and the native backend searches it (`miramedia/indexers/sites/torznab_site.py`).

| ID | Requirement |
|---|---|
| REQ-IDX-001 | The app must search only the backends that the configuration enables. |
| REQ-IDX-002 | The Prowlarr backend must send the API key in the `X-Api-Key` header. |
| REQ-IDX-003 | The Prowlarr backend must keep the indexer list in memory for 30 seconds. The list belongs to one backend object, and each `IndexerService` object creates its own. |
| REQ-IDX-004 | For each query, the Prowlarr backend must search at most 4 indexers at the same time and must request at most 500 results from each. |
| REQ-IDX-005 | The Prowlarr backend must select indexers by the TV and movie search capabilities that Prowlarr reports. |
| REQ-IDX-006 | The Jackett backend must read the capabilities of an indexer before it searches the indexer. |
| REQ-IDX-007 | The Jackett backend must skip an indexer that fails and must continue with the other indexers. |
| REQ-IDX-008 | A custom Torznab site must return an empty list when its search request fails. |
| REQ-IDX-009 | The Torznab parser must skip an item that it cannot parse and must keep the other items. |
| REQ-IDX-010 | The Torznab parser must read XML through `miramedia/xml_safety.py`. |
| REQ-IDX-011 | The Torznab parser must skip an item with a missing or invalid size. |

The Torznab parser (`miramedia/indexers/backends/torznab_mixin.py`) converts volume factors to flags:

| Factor | Value | Flag |
|---|---|---|
| Download | 0 | `freeleech` |
| Download | 0.25 | `freeleech25` |
| Download | 0.5 | `halfleech` |
| Download | 0.75 | `freeleech75` |
| Upload | 2 | `doubleupload` |

### Query variants

`miramedia/indexers/service.py` and `miramedia/indexers/query_text.py` make the search texts.

| ID | Requirement |
|---|---|
| REQ-IDX-012 | The first query variant must be the sanitized full name of the title. |
| REQ-IDX-013 | A season search must add a suffix such as `S01`, and an episode search must add a suffix such as `S01E02`. The search for a special that does not stream uses the special title without a suffix. |
| REQ-IDX-014 | When a name has a colon and the title has a year, the app must also search the text before the colon together with the year. |
| REQ-IDX-015 | The app must not use the short text before the colon for the name "Star Trek", because the text matches a full franchise. |
| REQ-IDX-016 | A season or episode search must include the aliases that a user added. It must skip an alias that has less than 2 characters, repeats a name, or is only the first words of the show name. It must use at most 20 user aliases. |
| REQ-IDX-017 | A show search must use provider aliases only to fill a total of 2 alias slots. |

A movie search does not use aliases for the query. An episode search sends the episode query through the season search of each backend, so it can return season packs.

### Search fan-out

`IndexerService` (`miramedia/indexers/service.py`) runs a search in these steps:

1. It creates the enabled backends.
2. It builds the query variants.
3. It gives the database connection back to the pool.
4. It runs each pair of query variant and backend in a worker thread.
5. It merges the results and removes duplicates.
6. It saves the results in one commit.

The caller then filters by season or episode and scores the results. The callers are `miramedia/movies/service.py`, `miramedia/shows/service.py`, `miramedia/media_service.py`, and `miramedia/torrents/search_stream.py`.

| ID | Requirement |
|---|---|
| REQ-IDX-018 | One search must run at most `MIRAMEDIA_INDEXER_FANOUT_LIMIT` pairs of query and backend at the same time. The default is 8. |
| REQ-IDX-019 | A backend that fails must not stop the other backends. |
| REQ-IDX-020 | The app must skip a backend after 3 consecutive failures, for 300 seconds. |
| REQ-IDX-021 | One success of a backend must clear its failure count. |
| REQ-IDX-022 | A movie, season, or episode search must remove a result when an earlier result has the same `download_url`. |
| REQ-IDX-023 | When a movie, season, or episode search merges its results, the kept result must have the highest seeder count of its duplicates. |
| REQ-IDX-024 | A search that does not stream must release the database connection before the network requests start. |
| REQ-IDX-025 | The app must save a batch of results without duplicates by ID, or by title, size, indexer, and download URL. |
| REQ-IDX-026 | One native search call must run at most `[indexers.native] max_concurrent_searches` sites at the same time. |
| REQ-IDX-027 | The native backend must stop waiting for its sites after `MIRAMEDIA_INDEXER_FANOUT_TIMEOUT` seconds. The default is 300. |
| REQ-IDX-028 | The native backend must return the results of the finished sites when the time limit passes. |
| REQ-IDX-029 | A native site must search TV or movies only when its class supports that kind. |
| REQ-IDX-030 | The app must set `last_success_at` for each site that returns results. |

The custom query search (`IndexerService.search`) does not remove duplicates. The stream removes duplicates by URL across all its chunks.

For a season, the show service keeps results whose season list has the season. For an episode, it keeps results with the episode, and packs of the season. For a special in season 0, it searches the show name and the special title. It then keeps results that share at least 60 percent of the distinct title words.

### Time limits

| Limit | Value | Scope |
|---|---|---|
| Site HTTP timeout | `[indexers] timeout_seconds` | One request |
| Connect timeout | 10 s | One connection |
| Mirror deadline | 300 s | All mirrors of one shared fetch |
| Minimum mirror slice | 5 s | One mirror |
| Native fan-out | 300 s | All sites of one query |
| Challenge solve | Sum of four `[cloudflare]` timeouts, 580 s by default | One solve |

The HTTP retry rules are in `miramedia/indexers/http_retry.py`:

| ID | Requirement |
|---|---|
| REQ-IDX-031 | A plain GET request of a site must retry at most one time on the same mirror. The HTTP transport can also repeat a failed connection one time for each request. |
| REQ-IDX-032 | The app must retry a plain GET request only after an error that the HTTP client raises, or after the statuses 408, 425, 429, 502, 503, and 504. |
| REQ-IDX-033 | Before a retry of a plain GET request, the app must wait for at least the `Retry-After` value when the value is 30 seconds or less. |
| REQ-IDX-034 | The app must not retry when `Retry-After` is more than 30 seconds. |
| REQ-IDX-035 | The app must not retry a response that is a Cloudflare or DDoS-Guard challenge. It must also not retry a status 503 whose `Server` header names `cloudflare` or `ddos-guard`, also without a challenge page. |

### Native sites

The registry is `miramedia/indexers/sites/__init__.py` (`get_preloaded_sites`). It has 16 sites. All sites are enabled by default.

| Name | Kinds | Access | `cloudflare_protected` | Class |
|---|---|---|---|---|
| `yts` | Movies | JSON API | No | `miramedia/indexers/sites/yts.py` |
| `eztv` | TV | JSON API | No | `miramedia/indexers/sites/eztv.py` |
| `ext` | TV, movies | HTML and a signed magnet request | Yes | `miramedia/indexers/sites/ext.py` |
| `thepiratebay` | TV, movies | JSON API | No | `miramedia/indexers/sites/thepiratebay.py` |
| `1337x` | TV, movies | HTML | Yes | `miramedia/indexers/sites/x1337.py` |
| `limetorrents` | TV, movies | HTML | No | `miramedia/indexers/sites/limetorrents.py` |
| `nyaa` | TV, movies | HTML | No | `miramedia/indexers/sites/nyaa.py` |
| `torrentdownloads` | TV, movies | HTML | No | `miramedia/indexers/sites/torrentdownloads.py` |
| `knaben` | TV, movies | JSON API | No | `miramedia/indexers/sites/knaben.py` |
| `torrentscsv` | TV, movies | JSON API | No | `miramedia/indexers/sites/torrentscsv.py` |
| `uindex` | TV, movies | HTML | Yes | `miramedia/indexers/sites/uindex.py` |
| `torrentdownload` | TV, movies | HTML | No | `miramedia/indexers/sites/torrentdownload.py` |
| `showrss` | TV | RSS | No | `miramedia/indexers/sites/showrss.py` |
| `tokyotosho` | TV, movies (anime) | RSS | No | `miramedia/indexers/sites/tokyotosho.py` |
| `nekobt` | TV, movies (anime) | JSON API | No | `miramedia/indexers/sites/nekobt.py` |
| `subsplease` | TV, movies (anime) | JSON API | No | `miramedia/indexers/sites/subsplease.py` |

Default addresses and special behavior:

| Name | Active URL | Other seeded mirrors | Behavior |
|---|---|---|---|
| `yts` | `https://movies-api.accel.li` | `https://yts.gg`, `https://yts.bz`, `https://yts.am` | Searches by IMDb ID when the movie has one. Limit 50. |
| `eztv` | `https://eztvx.to` | `https://eztv.wf`, `https://eztv.tf`, `https://eztv.yt`, `https://eztv1.xyz` | Reads up to 10 pages of 100 by IMDb ID. Keeps pages in memory for 600 s. |
| `ext` | `https://ext.to` | `https://ext2.to`, `https://search.extto.com`, `https://t.extto.com`, `https://extto.com` | Tries plain HTTP on each mirror first. Reads up to 15 rows. |
| `thepiratebay` | `https://apibay.org` | None | Searches a wider season text when it finds no pack. |
| `1337x` | `https://1337x.to` | `https://1337x.st`, `https://x1337x.ws`, `https://x1337x.eu`, `https://x1337x.cc` | Tries plain HTTP first. Reads up to 10 rows and their detail pages. |
| `limetorrents` | `https://www.limetorrents.fun` | `https://www.limetorrents.lol` | Reads up to 50 rows. |
| `nyaa` | `https://nyaa.si` | `https://nyaa.iss.ink`, `https://nyaa.land`, `https://nyaa.mom`, `https://nyaa.media` | Reads up to 50 rows. |
| `torrentdownloads` | `https://www.torrentdownloads.pro` | None | Reads up to 15 detail pages. |
| `knaben` | `https://api.knaben.org` | None | Covers many trackers. Limit 100. Hides unsafe and adult results. |
| `torrentscsv` | `https://torrents-csv.com` | None | The server returns up to 25 rows. |
| `uindex` | `https://uindex.org` | None | Its test reads the search page, because the challenge is there. |
| `torrentdownload` | `https://www.torrentdownload.info` | None | None. |
| `showrss` | `https://showrss.info` | None | Has recent episodes only. Gives no seeders and no size. |
| `tokyotosho` | `https://www.tokyotosho.info` | `https://www.tokyotosho.se`, `https://tokyo-tosho.net` | Gives no seeders. The query needs 2 characters. |
| `nekobt` | `https://nekobt.to` | None | Limit 100. Hides deleted, hidden, and waiting entries. |
| `subsplease` | `https://subsplease.org` | None | Rewrites the episode query. Gives no seeders. |

### The `BaseSite` contract

Each native site extends `BaseSite` (`miramedia/indexers/sites/base.py`).

| Member | Contract |
|---|---|
| `name` | The unique registry name. It is equal to the row name. |
| `url` | The default active URL. |
| `available_urls` | The seeded mirrors of the site. |
| `supports_tv`, `supports_movies` | The kinds that the search uses. |
| `cloudflare_protected` | True when the search is behind a challenge. Default is false. |
| `default_enabled` | The enabled value for a new row. Default is true. |
| `test_path` | The path that the site test requests. Default is empty. |
| `search` | Takes a query and a category. Returns results. |
| `search_show` | Takes a query, a show, and a season number. Returns results. |
| `search_movie` | Takes a query and a movie. Returns results. |

| ID | Requirement |
|---|---|
| REQ-IDX-036 | An error in one site must not change the results of another site. |
| REQ-IDX-037 | A site must report an unknown or negative seeder count as null. |
| REQ-IDX-038 | A site must build a magnet link only from a valid 40-character hexadecimal or 32-character base32 info hash. |
| REQ-IDX-039 | One search of a site that reads detail pages through the shared helper must read at most 3 at the same time. |

### Mirror policy

The owner sets this policy. Reviews of the site classes apply REQ-IDX-040, REQ-IDX-041, and REQ-IDX-046. The code applies the other rules.

| ID | Requirement |
|---|---|
| REQ-IDX-040 | A seeded mirror must be a domain that the tracker itself operates. (Not verified.) |
| REQ-IDX-041 | A seeded mirror must not be a third-party unblock proxy. |
| REQ-IDX-042 | An administrator must be able to change the order of seeded mirrors. |
| REQ-IDX-043 | An administrator must be able to disable a seeded mirror that is not the active URL. |
| REQ-IDX-044 | The app must reject the deletion of a seeded mirror. |
| REQ-IDX-045 | An administrator must be able to delete a user mirror that is not the active URL. |
| REQ-IDX-046 | A site whose search is behind a Cloudflare challenge must have `cloudflare_protected` set in its class. |
| REQ-IDX-047 | A `cloudflare_protected` site must stay enabled by default. |

### Mirror updates

The rules are in `miramedia/indexers/mirror_state.py`. The update is in `miramedia/indexers/repository.py`.

| ID | Requirement |
|---|---|
| REQ-IDX-048 | The app must derive `available_urls` from the enabled entries of `mirrors`, in order and without duplicates. |
| REQ-IDX-049 | The app must take the `source` of a mirror from storage and must ignore the value in the request. |
| REQ-IDX-050 | A new URL in an update must become a `user` mirror. |
| REQ-IDX-051 | The active URL must be in the mirror list and must be enabled. |
| REQ-IDX-052 | An update request must compare mirror URLs that are `https` origins in a normalized form, with a lowercase host and without the default port or the last slash. It must compare any other URL as trimmed text. Seeding and the creation of a site compare exact text. |
| REQ-IDX-053 | A new mirror of a native site must be an `https` origin without credentials, path, query, or fragment. The rule applies when a person creates the site and when a person updates it. A URL that breaks the rule must give 400. |
| REQ-IDX-054 | When an update request has both `mirrors` and `available_urls`, the app must use `mirrors`. |
| REQ-IDX-055 | An update that breaks a mirror rule must return status 400. |

The rejection text does not repeat a password from a URL.

### Mirror failover

`MirrorPreference` (`miramedia/indexers/mirrors.py`) keeps the last mirror that worked, in memory, for each site instance.

| ID | Requirement |
|---|---|
| REQ-IDX-056 | The search must put the active URL first in the initial mirror order. |
| REQ-IDX-057 | The search must try the last mirror that worked before the other mirrors. |
| REQ-IDX-058 | The preferred order must contain each enabled mirror one time. |
| REQ-IDX-059 | The shared plain GET fetch must give each mirror an equal part of the remaining time, with a minimum of 5 seconds. The sites `yts`, `ext`, `1337x`, and `knaben` use one time limit for all mirrors, without equal parts. |
| REQ-IDX-060 | The HTML, JSON, and magnet fetches of a native site must reject a response whose final origin is not a configured mirror or its `www.` form. A request to an `https` mirror must not accept a plain HTTP answer. The search must then try the next mirror. |
| REQ-IDX-126 | One function, `_require_tracker_origin` in `miramedia/indexers/sites/base.py`, must hold the origin rule for each native site and for the site test. |
| REQ-IDX-127 | The app must keep solver cookies only for the host of the tracker. |
| REQ-IDX-128 | The magnet request of `ext` must check each redirect and follow at most 2 redirects. |
| REQ-IDX-061 | A mirror failure must increase the `indexer_mirror_failures` counter in the shared fetch. |

The shared fetch stops at the first mirror that answers, also when the answer has no results. If all mirrors fail, the site returns no results. `yts`, `ext`, and `1337x` have their own mirror loops. `ext` tries the next mirror when a page has no result table.

### Seeding at startup

`miramedia/startup.py` calls `seed_preloaded_sites` (`miramedia/indexers/seed.py`) at each start. The step commits one time and then clears the native backend cache of the process.

| ID | Requirement |
|---|---|
| REQ-IDX-062 | Seeding must create a row for each site in the registry that has no row. |
| REQ-IDX-063 | Seeding must give each preloaded site a fixed ID that comes from its name. |
| REQ-IDX-064 | Seeding must keep the active URL, the enabled value, the priority, and the mirror order of an existing row, unless the active URL is retired. |
| REQ-IDX-065 | Seeding must add a new code mirror to an existing row as an enabled `seeded` mirror. |
| REQ-IDX-066 | Seeding must change a mirror that the code dropped to a `user` mirror, unless the mirror is retired (REQ-IDX-068). |
| REQ-IDX-125 | Seeding must change a `user` mirror to `seeded` when the code has the same URL. |
| REQ-IDX-067 | Seeding must delete the rows of retired sites. The retired sites are `torrentgalaxy` and `bittorrented`. |
| REQ-IDX-068 | Seeding must delete retired mirrors. These are `https://1337xx.to` for `1337x` and `https://yts.mx` for `yts`. |
| REQ-IDX-069 | When the active URL is retired, seeding must select the first enabled mirror. |
| REQ-IDX-070 | When the active URL is retired and no mirror is enabled, seeding must enable the default URL and select it. |

### Site management

| ID | Requirement |
|---|---|
| REQ-IDX-071 | The site list must be in order of priority, then name. |
| REQ-IDX-072 | The API must return a mask in place of a stored API key. |
| REQ-IDX-073 | An update with the mask as the API key must keep the stored key. |
| REQ-IDX-074 | A creation request with the mask as the API key must store an empty key. |
| REQ-IDX-075 | The app must reject the deletion of a preloaded site with status 403. |
| REQ-IDX-076 | The app must clear the native backend cache of the process after each site change. |

An update ignores fields with a null value, so a client cannot set a field to null.

### Site test

`miramedia/indexers/site_test.py` tests one site. It uses a separate HTTP client from the search.

1. For a Torznab site, the test requests `t=caps` at the active URL.
2. For a native site, the test requests `test_path` at each mirror until one answers with success and no challenge.
3. If no mirror answers with success and one or more answers are challenges, the test uses the Cloudflare bypass.
4. The test saves the result in `last_test_status` and `last_test_at`.

| ID | Requirement |
|---|---|
| REQ-IDX-077 | Each test request must have a timeout of 15 seconds. |
| REQ-IDX-078 | A test must fail with a hint to enable the bypass when no mirror answers with success, one or more mirrors show a challenge, and the bypass is disabled. |
| REQ-IDX-079 | When no mirror answers with success and the bypass is enabled, a test must succeed without a new solve if the session cache has a clearance for the domain of a challenged mirror. |
| REQ-IDX-080 | A test must give a `native` or `remote` solve a limit of 180 seconds. The test can first wait up to 185 seconds for another solve of the same domain, and it waits up to 190 seconds for the result. The other solvers do not use this limit. See the known gaps. |
| REQ-IDX-081 | A successful test must also set `last_success_at`. |
| REQ-IDX-082 | A test of a custom site must save `cloudflare_protected` as true when the first response is a challenge. It must save false for any other response, and also after a timeout or a connection error. |
| REQ-IDX-083 | A test of a native site whose name is in the registry must save the class value of `cloudflare_protected`. For an unknown name, REQ-IDX-082 applies. An unexpected request error ends the test before the save. |
| REQ-IDX-129 | A test of a native site must not accept an answer from a domain that is not a configured mirror. It must then try the next mirror. |

The test proves that the site is reachable. It does not prove that the parser works. The `result_count` field is always 0.

### Result parsing

`miramedia/indexers/schemas.py` reads quality, season, and episode from the title.

| ID | Requirement |
|---|---|
| REQ-IDX-084 | A resolution of 2160, 1440, 1080, 720, 576, 480, 360, or 240 in the title, with or without `p`, must win over a word such as `4k` or `HDTV`. The parser does not read `1080i` as a resolution. |
| REQ-IDX-085 | A title without a known quality marker must have the quality `unknown`. |
| REQ-IDX-086 | The API must not return `download_url` in a search result. |

### Scoring

`evaluate_indexer_query_results` (`miramedia/indexers/scoring.py`) runs these steps in order. A result that fails a gate leaves the list.

| Step | Rule | Effect |
|---|---|---|
| 1 | Seeders are less than `minimum_seeders` | Drop |
| 2 | Seeders are more than `maximum_seeders` | Drop |
| 3 | Size is outside `min_size_mb` and `max_size_mb` | Drop |
| 4 | Title is not relevant to the media or the custom query | Drop |
| 5 | Custom TV query, and the title has no TV marker | Drop, unless the query has the word "special" |
| 6 | Movie search, and the title has a TV marker | Drop |
| 7 | Movie search, and the title has years but not the movie year | Drop |
| 8 | Rule sets of the library | Add or subtract |
| 9 | Quality option, then codec option | Add, or drop |
| 10 | Languages and recency | Add or subtract |
| 11 | Score is 0 or less | Drop |
| 12 | Sort | Order the list |

| ID | Requirement |
|---|---|
| REQ-IDX-087 | A seeder limit of 0 must disable that limit. |
| REQ-IDX-088 | The seeder limits must not apply to usenet results. |
| REQ-IDX-089 | The app must count unknown seeders as 0 for the minimum limit. |
| REQ-IDX-090 | The app must keep a result with unknown seeders when only the maximum limit is set. |
| REQ-IDX-091 | A size limit of 0 must disable that limit. |
| REQ-IDX-092 | Without a custom query, the title must start with the name or an alias, and a release marker or the end must follow. The app compares normalized text and ignores bracket groups at the start. REQ-IDX-093 and REQ-IDX-095 are exceptions. |
| REQ-IDX-093 | Without a custom query, the app must skip the title check for a result that the source marks as matched by external ID. Only `eztv` sets this mark. The other checks still apply. |
| REQ-IDX-094 | With a custom query, the title must contain each word of the query and must match its season and episode markers. |
| REQ-IDX-095 | The name before a colon must match only when the media year follows it directly and the title has no other year. |
| REQ-IDX-096 | The year check of a movie search must keep a title that has no year. |
| REQ-IDX-097 | A rule set must apply when it names the library of the media, or `ALL_TV` for a show, or `ALL_MOVIES` for a movie. |
| REQ-IDX-098 | In each rule set that applies, a title rule must add its modifier one time when one or more of its keywords match. |
| REQ-IDX-099 | A title keyword must match as a full word, without a difference between uppercase and lowercase. |
| REQ-IDX-100 | A flag rule must compare flags as exact text. |
| REQ-IDX-101 | A disabled rule or option must have no effect on the score. The `quality` and `codec` filters of the search routes still accept the name of a disabled option. |
| REQ-IDX-102 | The first enabled quality option that matches must set the quality modifier, unless the quality preference is an empty list. |
| REQ-IDX-103 | The first enabled codec option that matches must set the codec modifier, unless the codec preference is an empty list. |
| REQ-IDX-104 | A rejected language in the title must subtract 10000. |
| REQ-IDX-105 | One or more preferred languages in the title must add 100 one time. |
| REQ-IDX-106 | The recency bonus must decrease in a straight line to 0 at `recency_decay_days`. |
| REQ-IDX-107 | The app must return only results with a score of more than 0. |

A media item has one preference list for quality and one for codec:

| Preference | Meaning |
|---|---|
| Null | Use the global options. A result must match an enabled option. |
| Empty list | Any. A result must match an enabled option, but no modifier applies. |
| List with names | The first enabled option that matches must be in the list. |

A rule in two applicable rule sets adds its modifier two times.

The final order is:

1. Quality, from `uhd` to `unknown`.
2. Score, from high to low.
3. Usenet before torrent.
4. For usenet, the greater `age` value first. For torrents, more seeders first.

Quality comes before score. A higher score cannot move an `hd` result before a `fullhd` result.

The [downloads](downloads.md) domain uses the first result of this list for an automatic download, subject to its own checks.

### Score preview

`POST /api/v1/indexers/scoring/preview` scores one title that the client supplies. It returns the total and one entry for each rule. The preview uses -10000000 for a failed quality, codec, or seeder check. It reports a rule that is in no rule set. It does not check size, relevance, or year.

### Decision trace

`miramedia/indexers/scoring_observer.py` can record why each result stayed or left. `miramedia/indexers/explanation.py` prepares the public answer. The route is `POST /api/v1/torrents/acquisition-explanations`, which the [downloads](downloads.md) domain owns.

| ID | Requirement |
|---|---|
| REQ-IDX-108 | The trace must not change the results, the order, or the scores. |
| REQ-IDX-109 | The trace must keep at most 50 candidates, and at most 200 events for each candidate. |
| REQ-IDX-110 | The answer must hide magnet links, HTTP links, and the values of keys such as `passkey`, `apikey`, `rsskey`, `torrent_pass`, `token`, `auth`, `secret`, and `password` in names. |
| REQ-IDX-111 | An administrator must have at most one explanation in progress in each process. |
| REQ-IDX-112 | An explanation must stop after 180 seconds. |

### Cloudflare bypass

One `CloudflareBypass` object exists in each process (`miramedia/cloudflare/singleton.py`). Native sites and one subtitle provider share it.

The flow for a `cloudflare_protected` site has these steps:

1. `CloudflareSession` (`miramedia/cloudflare/session.py`) requests the page with `curl_cffi`. It uses a browser profile, the cached cookies, and the cached user agent.
2. If the answer is a challenge or an HTTP error, the site calls the solver for the same URL. `ext` calls the solver only for a challenge.
3. The solver returns the page HTML. It caches the cookies when it gets cookies.
4. The next request uses the cached clearance without a solve.

`1337x` and `ext` first try a plain HTTP request before step 1.

The setting `[cloudflare] solver` selects one solver. The app does not change to a second solver after a failure.

| Solver | Where it runs | Returns cookies | Warm-up at startup |
|---|---|---|---|
| `native` | Chromium in the app container, through `nodriver` | Yes | Yes |
| `remote` | A Chromium that the operator supplies at `http://host:port` or `host:port` | Yes | Yes |
| `byparr` | An HTTP service of the operator | Yes, when the service gives them | No |
| `flaresolverr` | An HTTP service of the operator | Yes, when the service gives them | No |
| `browser_run` | The Cloudflare Browser Run API | No | No |
| `firecrawl` | The Firecrawl API | No | No |

With a solver that returns no cookies, each protected request needs a new solve.

| ID | Requirement |
|---|---|
| REQ-IDX-113 | The app must detect a challenge from status 403 or 503 together with a Cloudflare marker. |
| REQ-IDX-114 | The solver must do nothing when `[cloudflare] enabled` is false. |
| REQ-IDX-115 | The app must keep a clearance in memory by domain for `cookie_ttl_seconds`. |
| REQ-IDX-116 | A successful request of the shared fetch or of `1337x` must extend the clearance by `cookie_ttl_seconds` when its session holds a `cf_clearance` or `__cf_bm` cookie. The cookie can be new or cached. `ext` and the subtitle provider `subsource` do not extend it. |
| REQ-IDX-117 | The app must send the cached user agent together with the cached cookies. |
| REQ-IDX-118 | The app must run only one solve at a time for each domain. |
| REQ-IDX-119 | The app must stop solves for a domain for 600 seconds after 3 consecutive failures. |
| REQ-IDX-120 | One process must run at most `MIRAMEDIA_CHROMIUM_CONCURRENCY` solves with the `native` or `remote` solver at the same time. The default is 1, and a lower value becomes 1. The warm-up at startup does not count. |
| REQ-IDX-121 | The app must restart its local browser after `MIRAMEDIA_BYPASS_MAX_FETCHES` navigations. The default is 25, and a value of 0 or less disables the restart. For a remote browser, the app opens a new connection and does not restart the browser. |
| REQ-IDX-122 | The app must stop only the browser processes that it started, unless `MIRAMEDIA_CHROMIUM_NUKE` is `1`. |
| REQ-IDX-123 | A failure of an external solver must give no result. The bypass must catch an error that the solver raises. |
| REQ-IDX-124 | A solve that returns no HTML must count as a failure. For the `native` and `remote` solvers, a page with an empty body must also count as a failure. |

A page has one of these states during a native or remote solve:

| State | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| UNKNOWN | The page is not clear yet. | All states | The next page check |
| INTERSTITIAL | A waiting page without a control. | All states | The next page check |
| WIDGET | The page shows a challenge control. | All states | The next page check |
| CONTENT | The page is the real page. | None. The solve succeeds. | The next page check |
| ERROR | The page shows a browser or server error. | All states, after a reload | The next page check |
| BLOCKED | Cloudflare denies the client. | None. The solve fails. | The next page check |

The solver checks the page each second. It tries the challenge control each 15 seconds. It reloads the page at most 2 times.

`miramedia/startup.py` starts the browser warm-up when the bypass and `warmup_on_startup` are enabled. The startup tasks wait for the browser, and continue when the wait ends. The shutdown closes the browser and the shared HTTP client.

## API

All routes need a superuser. The code is `miramedia/indexers/router.py`.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/indexers/sites` | Superuser | List the sites. |
| POST | `/api/v1/indexers/sites` | Superuser | Create a site. Returns 201. |
| GET | `/api/v1/indexers/sites/{site_id}` | Superuser | Get one site. Returns 404 for an unknown ID. |
| PUT | `/api/v1/indexers/sites/{site_id}` | Superuser | Update a site and its mirrors. |
| DELETE | `/api/v1/indexers/sites/{site_id}` | Superuser | Delete a custom site. Returns 204. |
| GET | `/api/v1/indexers/sites/{site_id}/test/stream` | Superuser | Test a site and stream the progress. |
| POST | `/api/v1/indexers/scoring/preview` | Superuser | Score one title. |

The test stream uses server-sent events:

| Event | Data |
|---|---|
| `status` | `message` |
| `result` | `success`, `message`, `cloudflare_detected`, `cloudflare_solved`, `result_count` |
| `done` | Empty object |

The preview body has `title`, `flags`, `seeders` (default 1), and `age_days` (default 0). The answer has `total` and `breakdown`. Each breakdown entry has `rule`, `matched`, `delta`, and `reason`.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `purge_old_indexer_query_results_task` | `background` | `15 3 * * *` | Delete old rows of `indexer_query_result`. | It deletes only rows older than a cutoff time. |

The code is `miramedia/scheduler_tasks/maintenance.py`. The key `[misc] indexer_query_result_retention_days` sets the limit. The default is 7 days. A value of 0 or less disables the purge. See [background jobs](../background-jobs.md).

## Configuration

The defaults are the code defaults in `miramedia/indexers/config.py` and `miramedia/cloudflare/config.py`. `config.example.toml` has some different values. The text below names each difference.

### Section `[indexers]`

| Key | Default | Effect |
|---|---|---|
| `[indexers] timeout_seconds` | 60 | Timeout of one HTTP request for all backends. |
| `[indexers] minimum_seeders` | 0 | Minimum seeders of a torrent. 0 disables it. |
| `[indexers] maximum_seeders` | 0 | Maximum seeders of a torrent. 0 disables it. |
| `[indexers] min_size_mb` | 0 | Minimum size. 0 disables it. |
| `[indexers] max_size_mb` | 0 | Maximum size. 0 disables it. |
| `[indexers] preferred_languages` | Empty list | A match adds 100. |
| `[indexers] rejected_languages` | Empty list | A match subtracts 10000. |
| `[indexers] recency_bonus` | 0 | Maximum bonus for a new release. |
| `[indexers] recency_decay_days` | 30 | Days until the bonus is 0. |

### Sections `[indexers.prowlarr]`, `[indexers.jackett]`, and `[indexers.native]`

| Key | Default | Effect |
|---|---|---|
| `[indexers.prowlarr] enabled` | false | Enables the Prowlarr backend. |
| `[indexers.prowlarr] url` | `http://localhost:9696` | Address of the server. |
| `[indexers.prowlarr] api_key` | Empty | API key of the server. |
| `[indexers.jackett] enabled` | false | Enables the Jackett backend. |
| `[indexers.jackett] url` | `http://localhost:9696` | Address of the server. The example file uses port 9117. |
| `[indexers.jackett] api_key` | Empty | API key of the server. |
| `[indexers.jackett] indexers` | `["all"]` | Names of the Jackett indexers to search. |
| `[indexers.native] enabled` | false | Enables the native backend. The example file sets true. |
| `[indexers.native] max_concurrent_searches` | 5 | Sites that one query searches at the same time. |
| `[indexers.native] disabled_sites` | Empty list | No effect. See the known gaps. |
| `[indexers.native] custom_torznab_sites` | Empty list | No effect. See the known gaps. |

The table `[[indexers.native.custom_torznab_sites]]` accepts `name`, `url`, `api_key`, `supports_tv`, `supports_movies`, `categories_tv`, `categories_movies`, and `cloudflare_protected`.

### Section `[[indexers.quality_options]]`

Each entry has `name`, `keywords`, `score_modifier` (default 0), and `enabled` (default true). At least one entry must be enabled.

| Default entry | Keywords | Modifier |
|---|---|---|
| `4K (UHD)` | `2160p`, `4k`, `uhd` | 400 |
| `1080p (Full HD)` | `1080p`, `1080i` | 300 |
| `720p (HD)` | `720p` | 200 |
| `SD` | `480p`, `576p`, `sdtv`, `dvdrip` | 100 |

### Section `[[indexers.codec_options]]`

The fields are the same as for a quality option. At least one entry must be enabled.

| Default entry | Modifier |
|---|---|
| `H.265 (HEVC)` | 300 |
| `H.264 (AVC)` | 200 |
| `AV1` | 100 |

### Sections for scoring rules

| Section | Fields | Default |
|---|---|---|
| `[[indexers.title_scoring_rules]]` | `name`, `keywords`, `score_modifier`, `enabled` | `Reject cam/workprint` and `Reject executable payloads`, each with -10000 |
| `[[indexers.indexer_flag_scoring_rules]]` | `name`, `flags`, `score_modifier`, `enabled` | Empty list |
| `[[indexers.scoring_rule_sets]]` | `name`, `libraries`, `rule_names` | `Reject low-quality sources`, for `ALL_TV` and `ALL_MOVIES` |

The example file has other rules: `avoid_cam`, `avoid_exe`, `prefer_freeleech`, `reject_nuked`, and the rule set `default`.

`miramedia/settings/normalize.py` converts the old quality and codec rule sections, the old Cloudflare section names, and the old timeout of each backend.

### Section `[cloudflare]`

| Key | Default | Effect |
|---|---|---|
| `[cloudflare] enabled` | false | Enables the bypass. |
| `[cloudflare] solver` | `native` | Selects the solver. |
| `[cloudflare] proxy` | Empty | Proxy for the session and the solver. |
| `[cloudflare] browser_path` | Empty | Path of the Chromium binary. |
| `[cloudflare] cookie_ttl_seconds` | 1800 | Life of a clearance in memory. |
| `[cloudflare] impersonate_profile` | `chrome131` | Browser profile for `curl_cffi`. |
| `[cloudflare] warmup_on_startup` | true | Starts the browser at startup. |
| `[cloudflare] browser_launch_timeout_seconds` | 240 | Time for the browser start. |
| `[cloudflare] page_load_timeout_seconds` | 150 | Time for the page load. |
| `[cloudflare] challenge_wait_seconds` | 10 | Wait before the first page check. |
| `[cloudflare] solve_timeout_seconds` | 180 | Time for the challenge. |
| `[cloudflare.remote] endpoint` | Empty | `http://host:port` or `host:port` of the remote browser. |
| `[cloudflare.byparr] url` | `http://byparr:8191` | Address of the service. |
| `[cloudflare.flaresolverr] url` | `http://flaresolverr:8191` | Address of the service. |
| `[cloudflare.browser_run] account_id` | Empty | Cloudflare account. |
| `[cloudflare.browser_run] api_token` | Empty | API token. |
| `[cloudflare.firecrawl] api_key` | Empty | API key. |
| `[cloudflare.firecrawl] base_url` | `https://api.firecrawl.dev` | Address of the API. |

### Environment variables

| Key | Default | Effect |
|---|---|---|
| `MIRAMEDIA_INDEXER_FANOUT_LIMIT` | 8 | Pairs of query and backend at the same time in one search. |
| `MIRAMEDIA_INDEXER_FANOUT_TIMEOUT` | 300 | Seconds for all native sites of one query. |
| `MIRAMEDIA_INDEXER_CIRCUIT_FAILURES` | 3 | Failures before the app skips a backend. |
| `MIRAMEDIA_INDEXER_CIRCUIT_COOLDOWN_SECONDS` | 300 | Seconds that the app skips the backend. |
| `MIRAMEDIA_CHROMIUM_CONCURRENCY` | 1 | Chromium operations at the same time. |
| `MIRAMEDIA_BYPASS_BREAKER_THRESHOLD` | 3 | Solve failures before the app stops solves for a domain. |
| `MIRAMEDIA_BYPASS_BREAKER_COOLDOWN` | 600 | Seconds that the app stops solves. |
| `MIRAMEDIA_BYPASS_MAX_FETCHES` | 25 | Navigations before a browser restart. |
| `MIRAMEDIA_CHROMIUM_NUKE` | Not set | `1` stops all Chromium processes on the host or container. |

## User interface

The page `/dashboard/system/indexers` is `web/src/app/(dashboard)/dashboard/system/indexers/page.tsx`.

- The list has search, filters, sort, and groups. The groups are type, status, and health.
- A health label shows Healthy or Failed from the last test. A site without a test has no label.
- Bulk actions enable or disable the selected sites.
- Row actions are Test, Edit, Manage Mirrors, and Delete. Delete is only for custom sites.
- The add dialog creates a custom Torznab site. It uses the categories 5000 and 2000.
- The edit dialog changes the name, the active URL, the priority, the enabled value, and the supported kinds. It shows the Cloudflare switch only when the bypass is enabled.

The dialog `web/src/components/providers/manage-urls-dialog.tsx` manages mirrors. The user can change the order, enable or disable a mirror, select the active mirror, and add a mirror. The user can delete only user mirrors. Save sends one request with the full list.

The settings pages have the other options:

| File | Options |
|---|---|
| `web/src/app/(dashboard)/dashboard/system/settings/tabs/indexers-tab.tsx` | Result retention, timeout, native backend, Prowlarr, Jackett |
| `web/src/app/(dashboard)/dashboard/system/settings/tabs/scores-tab.tsx` | Seeders, sizes, languages, recency, options, rules, rule sets |
| `web/src/app/(dashboard)/dashboard/system/settings/tabs/general-tab.tsx` | Cloudflare bypass |

The scoring tab shows a warning for a rule that is in no rule set. It does not let the user disable the last quality or codec option. It has a preview (`web/src/components/system/scoring-preview.tsx`).

Shared code is in `web/src/lib/indexers.ts`, `web/src/hooks/use-indexer-sites.ts`, `web/src/hooks/use-indexer-site-test.ts`, and `web/src/components/providers/indexer-list-config.tsx`.

The user guides are `web/content/docs/configuration/indexers.mdx`, `web/content/docs/configuration/scoring.mdx`, `web/content/docs/configuration/cloudflare.mdx`, and `web/content/docs/features/search-and-scoring.mdx`.

## Failure handling and invariants

| Failure | Result |
|---|---|
| A site raises an error | The site returns no results. The other sites continue. |
| A site does not finish in time | The site returns no results. Its thread continues until its own limit. |
| A mirror fails | The search tries the next mirror. |
| A backend fails 3 times | The search skips the backend for 300 seconds. |
| A challenge does not clear | The site returns no results. The domain failure count increases. |
| Chromium is not installed | The log shows one hint. Protected requests fail. |
| The app restarts | Clearances, breakers, and mirror preferences are lost. |
| The client closes a site test | The app cancels the task. A solve that runs in a thread stops at its own limit. |

These statements are always true:

- `available_urls` is equal to the enabled mirrors after each write through the repository.
- A mirror preference changes the order only. It never removes a mirror.
- The app does not hold a database connection during the network requests of a search that does not stream.
- Each circuit breaker, session cache, and backend cache belongs to one process.

`miramedia/indexers/metrics.py` has the counters `indexer_site_searches` and `indexer_mirror_failures`. The first counter has the outcomes `results`, `empty`, `error`, and `timeout`. All custom sites use the label `custom`.

## Security

- Each route of this domain needs a superuser.
- The API never returns a stored API key or a `download_url`.
- The error messages of the Cloudflare code show only the origin of a URL. The error message of a failed custom Torznab search shows only the site name and the type of the error.
- The XML parser rejects unsafe entities.
- Each fetch of a native site rejects an answer from an origin that is not a configured mirror (REQ-IDX-060).
- A new native mirror must use `https` and must not contain credentials.
- The `browser_run` and `firecrawl` solvers send the page address to a third party. The address includes the search text.
- The remote browser endpoint has full control of the browser session. The operator must keep it on a private network.

See [security](../security.md).

## Tests

| Topic | Files |
|---|---|
| Scoring and relevance | `tests/test_scoring.py`, `tests/test_scoring_observer.py`, `tests/test_search_filters.py` |
| Explanation | `tests/test_acquisition_explanation.py`, `tests/test_acquisition_explanation_contract.py`, `tests/test_acquisition_metrics.py` |
| Fan-out, breaker, query variants | `tests/test_indexer_service.py`, `tests/test_indexer_alternative_titles.py`, `tests/test_native_success_recording.py` |
| HTTP retry | `tests/test_indexer_http.py` |
| Mirrors | `tests/test_indexer_mirrors.py`, `tests/test_indexer_mirror_state.py`, `tests/test_indexer_mirror_wiring.py` |
| Seeding | `tests/test_indexer_seed.py` |
| Site test | `tests/test_indexer_site_test.py` |
| Site parsers | `tests/test_indexer_site_parsing.py`, `tests/test_ext_parsing.py`, `tests/test_torrentdownloads_parsing.py`, `tests/test_indexer_site_knaben.py`, `tests/test_indexer_site_nekobt.py`, `tests/test_indexer_site_showrss.py`, `tests/test_indexer_site_subsplease.py`, `tests/test_indexer_site_tokyotosho.py`, `tests/test_indexer_site_torrentdownload.py`, `tests/test_indexer_site_torrentscsv.py`, `tests/test_indexer_site_uindex.py` |
| Size and seeders | `tests/test_indexer_parse_size.py`, `tests/test_indexer_seeders.py`, `tests/test_indexer_result_seeders_contract.py`, `tests/integration/test_indexer_query_result_seeders.py` |
| Prowlarr, Jackett, Torznab | `tests/test_prowlarr.py`, `tests/test_jackett_log_redaction.py`, `tests/test_torznab_mixin.py` |
| Log redaction | `tests/test_indexer_log_redaction.py` |
| Cloudflare | `tests/test_cloudflare_session.py`, `tests/test_cloudflare_solvers.py`, `tests/test_cloudflare_state.py` |
| Purge task | `tests/test_scheduler_maintenance_tasks.py` |
| Web | `web/src/lib/indexers.test.ts`, `web/src/hooks/use-indexer-sites.test.tsx`, `web/e2e/settings.spec.ts` |

Test gaps:

- No test runs the browser solve against a real challenge.
- No test runs a parser against a live site. A change of a site layout is visible only in use.
- The Jackett tests cover log redaction, not the search parameters.

## Known gaps

### Defects in the code

- `[indexers.native] disabled_sites` and `[indexers.native] custom_torznab_sites` have no effect. No code reads them. The guide and `config.example.toml` describe them as active.
- A media item with "Any" for quality and codec gets a score of 0 from the options. The final check then drops the result, unless another rule adds points. The guide says that the app keeps it.
- The age of a usenet result is in seconds, but the recency bonus uses days (`miramedia/indexers/backends/torznab_mixin.py`). A usenet result almost never gets the bonus.
- A Torznab torrent always has age 0. The sites `yts`, `eztv`, `thepiratebay`, `nyaa`, `limetorrents`, and `torrentdownloads` do the same. These results always get the full recency bonus.
- One Prowlarr indexer that fails removes all Prowlarr results of the query (`miramedia/indexers/backends/prowlarr.py`).
- The Prowlarr backend does not check the response status and does not skip disabled Prowlarr indexers.
- The Jackett backend reads the wrong capability for the TV IMDb ID, and it uses TV capabilities for movie IDs (`miramedia/indexers/backends/jackett.py`).
- The Jackett backend fails for an indexer whose capabilities have no TV or movie search element.
- The Torznab parser reads the upload factor as an integer. A value such as `1.0` removes the item.
- The search uses the class values of `supports_tv`, `supports_movies`, and `cloudflare_protected` for native sites. The same switches in the edit dialog have no effect on the search.
- A new name for a preloaded site breaks the link to its class. The search then skips the site with a warning.
- The API accepts any `site_type` text.
- A site test with an external Cloudflare solver ignores its limit of 180 seconds. The solver uses the sum of the four `[cloudflare]` timeouts, which is 580 seconds by default. `byparr` and `flaresolverr` get 30 seconds more. The code is in `miramedia/cloudflare/bypass.py` and `miramedia/cloudflare/solvers/__init__.py`.
- A test of a custom site saves `cloudflare_protected` as false after a timeout or a connection error (`miramedia/indexers/site_test.py`). The next search of a protected site then does not use the bypass.
- The Cloudflare flow of the shared fetch and of `ext` does not obey the mirror deadline. `1337x` gives its remaining time to the solve.
- A custom Torznab site raises an error when the answer is not valid XML (`miramedia/indexers/sites/torznab_site.py`). The native backend then records a site error.
- A custom Torznab site uses only its active URL. Its other mirrors have no effect on the search.
- `1337x` reads its detail pages with the plain client, also after a solve. A challenge there can remove the rows.
- The size step of the result order never runs, because an earlier step always returns first (`miramedia/indexers/schemas.py`).
- The first failure after the 600-second pause stops the solves for that domain again, because the failure count remains.
- An empty or invalid remote endpoint starts a local browser. An unknown solver name also uses the native solver.
- The explanation code calls `uncancel` on a task (`miramedia/indexers/explanation.py`). The repository rules do not permit this call.
- `miramedia/indexers/utils.py` is a deprecated module that only exports names from other modules.

### Limits

- The native backend keeps its timeout and its site limit until the next site change or a restart. A settings change alone does not update them.
- The Cloudflare bypass keeps the configuration object that it got when it started. A settings save replaces the live section, so the bypass needs a restart to use the change. The limit of parallel solves is different, because the bypass reads it from the live configuration.
- A site change clears the backend cache only in the process that handles the request. Other API processes and a separate scheduler process keep the old site list until a restart or their own change.
- The native backend hides the errors of its sites. The backend breaker almost never opens for it, and no breaker exists for each site.
- The site limit applies to each query variant, not to the full search.
- Priority changes the start order of the sites. It does not change the order of the results.
- Seeding does not refresh the supported kinds or the Cloudflare flag of an existing row.
- The site test uses a different HTTP client from the search. A site can pass the test and fail in a search.
- The score preview counts a rule one time, also when two rule sets have the rule.
- The example rule `reject_nuked` has no effect, because no parser sets the flag `nuked`.
- The Jackett name list has no field in the settings page.

### Differences between the guides and the code

- `web/content/docs/configuration/scoring.mdx` says that each word of the title must appear. The code compares the start of the title.
- The same guide says that a rule set can drop a result. The code drops a result only at the final check.
- The same guide says that flags match without a difference between uppercase and lowercase. The code compares exact text.
- The same guide names the default rules of the example file, not the code defaults. It also says that the bare words `cam` and `ts` are not in the rule, but the example file has them.
- The same guide says that size decides between equal results. This step never runs.
- `web/content/docs/configuration/cloudflare.mdx` says that the site test detects the Cloudflare flag. This is true only for custom sites.
- `.env.example` describes `MIRAMEDIA_BYPASS_MAX_FETCHES` as a limit for `curl_cffi` requests. The code counts browser navigations.
- The log hint for a missing browser names the image tag `miramedia:latest-cf`. The guide names a separate image repository without a `latest` tag.

### Not verified

- The parsers and the addresses of the native sites were not checked against the live sites.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-IDX-01 | Record the health of each mirror in memory. Move a mirror to the end for 300 seconds after 3 consecutive failures, and never skip it. | Candidate | Design 553 (local plan) |
| FUT-IDX-02 | Show failing mirrors in the mirror dialog, through a new read route. | Candidate | Design 553 (local plan) |
| FUT-IDX-03 | Show the provider kind of a site as a label. | Candidate | Native indexer refactor (local plan) |
| FUT-IDX-04 | Use one HTTP client and one Cloudflare rule for the site test and the search. | Candidate | Plan 550 (local plan) |
| FUT-IDX-05 | Remove `miramedia/indexers/utils.py` and give the relevance helpers public names. | Candidate | Plan 551 (local plan) |
| FUT-IDX-06 | Add tests for the browser solver, then divide `miramedia/cloudflare/bypass.py` into smaller modules. | Candidate | Plan 512 (local plan) |
| FUT-IDX-07 | Replay the decision for one selected candidate. | Candidate | Design 577 (local plan) |
| FUT-IDX-08 | Explain searches for specials and custom queries. | Candidate | Plan 632 (local plan) |
| FUT-IDX-09 | Remove `disabled_sites` and `custom_torznab_sites`, or make them work. | Proposal | Known gaps |
| FUT-IDX-10 | Keep an "Any" result with a score of 0. | Proposal | Known gaps |
| FUT-IDX-11 | Use days for `age` in all parsers, and null for an unknown age. | Proposal | Known gaps |
| FUT-IDX-12 | Keep the results of the other Prowlarr indexers when one indexer fails. | Proposal | Known gaps |
| FUT-IDX-13 | Correct the Jackett capability checks. | Proposal | Known gaps |
| FUT-IDX-14 | Apply indexer and Cloudflare settings changes without a restart. | Proposal | Known gaps |
| FUT-IDX-15 | Make the name and the class flags of a native site read-only in the API and the page. | Proposal | Known gaps |

Open questions:

- Must the per-mirror health replace the plan for a circuit breaker for each site?
- Is the replay of one candidate necessary, now that the explanation route exists?
- Must the live search stream also explain its decisions?
- Must priority change the order of equal results, or is the start order sufficient?
