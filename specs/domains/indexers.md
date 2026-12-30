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
- The `indexer_site`, `indexer_query_result`, `indexer_site_health`, `indexer_origin_limit`, `release_observation` and `release_catalog_budget` tables.
- Mirror rules, mirror failover, and site seeding.
- The scoring rules, the relevance rules, and the score calculation.
- The Cloudflare solver, its session cache, and its circuit breaker.

This domain does not own:

- The search routes, the search stream, the acquisition explanation route, and the download of a result. See [downloads](downloads.md).
- Release feeds, which reuse the scoring and relevance rules, and `latest()` of the native sites. See [feeds](feeds.md).
- The preferred quality and codec of a movie or a show. See [library](library.md).
- Subtitle providers, which reuse the Cloudflare session. See [subtitles](subtitles.md).
- The rules for settings storage and overrides. See [configuration](../configuration.md).
- The final identity of an installed file or client job. The optional catalog keeps a public v1 hash for matching only. The [downloads](downloads.md) domain verifies the selected live payload.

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
| `site_type` | varchar(20) | `torznab` | `native` or `torznab`. The API rejects unknown types. |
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
| `priority` | integer | 100 | A lower number starts first and breaks a scoring tie. |
| `config_revision` | integer | 1 | A settings change invalidates old reads and saved actions. |
| `last_success_at` | timestamptz | null | Last live search with results. |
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
| `age` | integer, null | Age in full days when the search ran. Null means that the source gives no date. |
| `score` | integer | Default 0. |
| `indexer` | text, null | Name of the source. |
| `created_at` | timestamptz | Default is the insert time. The purge task uses it. |

Indexes are `ix_indexer_query_result_created_at` and `idx_indexer_query_result_score_seeders`. The second index sorts by score, then by seeders with null last.

The nullable, indexed `source_site_id` references `indexer_site`. Deletion sets
it to null and retains `source_config_revision`. A missing, disabled or changed
source makes a saved native selection invalid. Results saved before this
migration and manual submissions have neither field. Uncertain client jobs
retain their original result until reconciliation. The media routes check
the permissions of the caller separately.

### Health and public observations

`indexer_site_health` keeps one row per site and operation. It holds the site
revision, bounded leases, failure count, retry times, timestamps, the last
report and a verified baseline. Deleting the site deletes its health rows.
`indexer_origin_limit` stores a digest of the scheme, host and effective port
with a deadline. A change of site settings cannot remove the provider delay.

`release_observation` stores bounded, expiring public metadata by site, hash
and media. `release_catalog_budget` serializes writes near the storage limit.
The optional evidence includes reason codes and at most 20 approved file
names. The catalog excludes private links, custom endpoints, raw responses
and searches. See [downloads](downloads.md) for authorization and recovery.

### Migrations

- `alembic/versions/2026_12_26_2300-bd9c2b8d691a_indexer_health_and_release_observations.py` adds site revisions, result attribution, health, observations, the budget and acquisition attempts. Stop consumers before downgrade. The migration locks attempts and refuses to proceed with an unresolved dispatch.

- `alembic/versions/3ae9e0afdc49_initial_schema.py` creates both tables.
- `alembic/versions/v0w1x2y3z4a5_add_indexer_mirrors.py` adds `mirrors` and fills it from `available_urls`.
- `alembic/versions/f5a6b7c8d9e0_nullable_indexer_query_result_seeders.py` lets `seeders` be null.
- `alembic/versions/52d2c1e81c75_release_age_in_days_and_removed_settings.py` lets `age` be null and changes the stored ages to days.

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
| REQ-IDX-005 | The Prowlarr backend must select the enabled indexers by the TV and movie search capabilities that Prowlarr reports. |
| REQ-IDX-006 | The Jackett backend must read the capabilities of an indexer before it searches the indexer. |
| REQ-IDX-007 | The Prowlarr and Jackett backends must skip an indexer that fails and must continue with the other indexers. When all indexers fail, the backend must report an error. |
| REQ-IDX-008 | A custom Torznab site tries another enabled URL on ordinary transport or parse failures. Access decisions stop the read. An API key must stay on the original scheme, host and effective port. |
| REQ-IDX-136 | A Torznab address must use HTTP or HTTPS with a host and no embedded credentials. Private servers are supported. Reject link-local and multicast IP addresses. |
| REQ-IDX-009 | The Torznab parser must skip an item that it cannot parse and must keep the other items. |
| REQ-IDX-010 | The Torznab parser must read XML through `miramedia/xml_safety.py`. |
| REQ-IDX-011 | The Torznab parser must read the size element or, if absent or empty, the Torznab or Newznab size attribute. Skip missing sizes and values outside the non-negative bigint range. |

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
4. It schedules each native site once for all variants. External backends can search separate variants.
5. It merges equivalent rows at the same source and preserves different candidates for scoring.
6. It saves a batch for ordinary searches. A stream saves live action IDs before publishing the chunk.

The caller then filters by season or episode and scores the results. The callers are `miramedia/movies/service.py`, `miramedia/shows/service.py`, `miramedia/media_service.py`, and `miramedia/torrents/search_stream.py`.

| ID | Requirement |
|---|---|
| REQ-IDX-018 | One search must run at most `MIRAMEDIA_INDEXER_FANOUT_LIMIT` pairs of query and backend at the same time. The default is 8. |
| REQ-IDX-019 | A backend that fails must not stop the other backends. |
| REQ-IDX-020 | A non-native backend that fails three times pauses for 300 seconds. One failed native site cannot pause other sites. |
| REQ-IDX-021 | One success of a backend must clear its failure count. |
| REQ-IDX-022 | Preserve source, flags, size and title variants until eligibility checks and scoring. Group magnets by one validated v1 hash, including equivalent base32 and hex encodings. |
| REQ-IDX-023 | Keep the complete winning row. Break ties deterministically. Do not transfer scores, seeders or credentials across sources. Unknown payloads may match only by exact URL at the same source. |
| REQ-IDX-024 | A search that does not stream must release the database connection before the network requests start. |
| REQ-IDX-025 | Save each distinct action ID once. A streamed preview has no download ID. |
| REQ-IDX-026 | One native search call must run at most `[indexers.native] max_concurrent_searches` sites at the same time. |
| REQ-IDX-027 | The native backend must stop waiting for its sites after `MIRAMEDIA_INDEXER_FANOUT_TIMEOUT` seconds. The default is 300. |
| REQ-IDX-028 | The native backend must return the results of the finished sites when the time limit passes. |
| REQ-IDX-029 | A native site must search TV or movies only when its class supports that kind. |
| REQ-IDX-030 | Only a live hit can set `last_success_at`. A test, cached page or valid empty response has its own outcome. |

The stream replaces previews and lower-ranked duplicates by opaque group ID. The optional `search_scope` joins concurrent selections for the same authorized media in one search dialog. The server still requires a live result ID for each action.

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
| REQ-IDX-032 | A native read may retry transient connection failures and statuses 408, 425, 502, 503 or 504. A 429 sets an origin hold immediately. |
| REQ-IDX-033 | Before a retry of a plain GET request, the app must wait for at least the `Retry-After` value when the value is 30 seconds or less. |
| REQ-IDX-034 | The app must not retry when `Retry-After` is more than 30 seconds. |
| REQ-IDX-035 | The app must not retry a response that is a Cloudflare or DDoS-Guard challenge. It must also not retry a status 503 whose `Server` header names `cloudflare` or `ddos-guard`, also without a challenge page. |

### Native sites

The registry is `miramedia/indexers/sites/__init__.py` (`get_preloaded_sites`). It has 18 sites. All sites are enabled by default.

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
| `therarbg` | Movies | JSON API | No | `miramedia/indexers/sites/therarbg.py` |
| `internetarchive` | Movies | Search and item metadata | No | `miramedia/indexers/sites/internetarchive.py` |

[Qualification evidence](../../tests/fixtures/indexer_sites/qualification/README.md)
explains the decision for each site. BitSearch, Anime Tosho and Bangumi Moe
have offline adapters only. They cannot be seeded or selected as native sites.

Default addresses and special behavior:

| Name | Active URL | Other seeded mirrors | Behavior |
|---|---|---|---|
| `yts` | `https://movies-api.accel.li` | `https://yts.pw`, `https://yts.gg`, `https://yts.bz`, `https://yts.am` | Searches by IMDb ID when the movie has one. Limit 50. |
| `eztv` | `https://eztvx.to` | `https://eztv.wf`, `https://eztv.tf`, `https://eztv.yt`, `https://eztv1.xyz` | Reads up to 10 pages of 100 by IMDb ID. Keeps pages in memory for 600 s. |
| `ext` | `https://ext.to` | `https://ext2.to`, `https://search.extto.com`, `https://t.extto.com`, `https://extto.com` | Tries plain HTTP on each mirror first. Reads up to 15 rows. |
| `thepiratebay` | `https://apibay.org` | None | Searches a wider season text when it finds no pack. |
| `1337x` | `https://1337x.to` | `https://1337x.st`, `https://x1337x.ws`, `https://x1337x.eu`, `https://x1337x.cc` | Tries plain HTTP first. Reads up to 10 rows and their detail pages. |
| `limetorrents` | `https://www.limetorrents.fun` | `https://www.limetorrents.lol` | Reads up to 50 rows. |
| `nyaa` | `https://nyaa.si` | `https://nyaa.iss.ink`, `https://nyaa.land`, `https://nyaa.mom`, `https://nyaa.media` | Reads up to 50 rows. |
| `torrentdownloads` | `https://www.torrentdownloads.pro` | None | Tests the search page. Reads up to 15 detail pages. |
| `knaben` | `https://api.knaben.org` | None | Covers many trackers. Limit 100. Hides unsafe and adult results. |
| `torrentscsv` | `https://torrents-csv.com` | None | The server returns up to 25 rows. |
| `uindex` | `https://uindex.org` | None | Its test reads the search page, because the challenge is there. |
| `torrentdownload` | `https://www.torrentdownload.info` | None | None. |
| `showrss` | `https://showrss.info` | None | Has recent episodes only. Gives no seeders and no size. |
| `tokyotosho` | `https://www.tokyotosho.info` | `https://www.tokyotosho.se`, `https://tokyo-tosho.net` | Tries the next mirror if the response lacks a valid RSS channel. Gives no seeders. The query needs 2 characters. |
| `nekobt` | `https://nekobt.to` | None | Limit 100. Hides deleted, hidden, and waiting entries. |
| `subsplease` | `https://subsplease.org` | None | Rewrites the episode query. Gives no seeders. |
| `therarbg` | `https://therarbg.to` | None | Reads up to 50 records. Rejects conflicting movie identifiers. |
| `internetarchive` | `https://archive.org` | None | Checks the item metadata, license, public torrent descriptor and video presence. |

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
| REQ-IDX-128 | The EXT session POST must refuse all redirects, including redirects to other configured mirrors. |
| REQ-IDX-061 | A mirror failure must increase the `indexer_mirror_failures` counter in the shared fetch. |
| REQ-IDX-130 | The app must record the consecutive failures of each mirror in memory. After 3 consecutive failures, the search must try the mirror last for 300 seconds. It must not skip the mirror. |
| REQ-IDX-131 | A Cloudflare request or solve of a search must not use more time than the remaining time of that search. |

The shared fetch stops at the first mirror that answers, also when the answer has no results. If all mirrors fail, the site returns no results. `yts`, `ext`, and `1337x` have their own mirror loops. `ext` tries the next mirror when a page has no result table.

### Seeding at startup

`miramedia/startup.py` calls `seed_preloaded_sites` (`miramedia/indexers/seed.py`) at each start. The step commits one time.

| ID | Requirement |
|---|---|
| REQ-IDX-062 | Seeding must create a row for each site in the registry that has no row. |
| REQ-IDX-063 | Seeding must give each preloaded site a fixed ID that comes from its name. |
| REQ-IDX-064 | Seeding must keep the active URL, the enabled value, the priority, and the mirror order of an existing row, unless the active URL is retired. It must copy the supported kinds and the Cloudflare flag from the class. |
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
| REQ-IDX-073 | An update with the mask as the API key must keep the stored key. It must answer 400 when a stored key would go to a scheme, host, or port that the site did not have before. |
| REQ-IDX-074 | A creation request with the mask as the API key must store an empty key. |
| REQ-IDX-075 | The app must reject the deletion of a preloaded site with status 403. |
| REQ-IDX-076 | The native backend must use a change of a site, of `[indexers.native]`, of the timeout, or of `[cloudflare]` at the next search, in each process. |
| REQ-IDX-132 | The API must answer 400 when a client changes the name, the supported kinds, or the Cloudflare flag of a native site. |
| REQ-IDX-133 | The API must accept only the site types `native` and `torznab`. A native site must have a name from the registry. |

An update ignores fields with a null value, so a client cannot set a field to null.

### Site test

`miramedia/indexers/site_test.py` requests a representative native path or
`t=caps` from the configured Torznab endpoint. The check is read-only at the
provider. It saves diagnostics locally.

| ID | Requirement |
|---|---|
| REQ-IDX-077 | Allow up to 15 seconds per request and 30 seconds per test. |
| REQ-IDX-078 | A confirmed challenge stops further requests. Suggest supported API, RSS or account access. A plain 403 indicates denial. |
| REQ-IDX-079 | A test must validate the response structure. A cached session or HTTP 200 alone cannot establish success. |
| REQ-IDX-080 | A test uses no external solver, browser profile or cloud fallback. |
| REQ-IDX-081 | Save the test time and status separately from a real search hit. |
| REQ-IDX-082 | A test cannot change a custom site's settings. Capabilities success alone cannot establish recovery of a failed RSS search. |
| REQ-IDX-083 | A test cannot change a built-in site's settings or mirror order. |
| REQ-IDX-129 | Check each GET redirect before sending the request. Reject unconfigured origins and credential changes. Do not follow POST redirects. |

### Health across processes

| ID | Requirement |
|---|---|
| REQ-IDX-137 | Use database time and a short site lock to admit two active reads, or one for a detail-heavy source. Release the connection before HTTP work. Count one terminal outcome per logical search. |
| REQ-IDX-138 | Track search and latest separately. Ignore expired, cancelled and superseded completions. Retain a cancelled slot until the reader exits or the lease expires. |
| REQ-IDX-139 | After three failures wait 60 seconds. Double the delay up to 30 minutes. A denial, challenge or authentication failure imposes at least 15 minutes. Permit one recovery probe. A valid empty search clears the failure count. A capabilities check alone cannot clear a search failure. |
| REQ-IDX-140 | Apply a 429 to every operation and test at the same origin. Honor `Retry-After`, with a 60-second default. Pause for review above 31 days. |
| REQ-IDX-141 | Accept valid rows before filtering titles. Separate explicit empty results from missing containers and entirely invalid rows. Reject an invalid mirror before promotion. |
| REQ-IDX-142 | Persist only canonical structural summaries. Two independent incompatible reads on one revision require review. Keep the old baseline until an administrator accepts a valid new parser revision. A changed read invalidates the review. |
| REQ-IDX-143 | The offline replay tool checks site, case, category, operation, format and parser revision before reading invented samples. It must refuse network traffic and must never install a proposed repair. |

### Local release catalog

| ID | Requirement |
|---|---|
| REQ-IDX-144 | Opt in to public observations only. Retain at most seven days. Pause ingestion at 25,000 rows or 128 MiB including indexes. Remove up to 500 expired records per pass. Resume writes below 80% of both storage limits. |
| REQ-IDX-145 | Start the live search immediately. Allow 150 ms for up to 20 authorized previews from the last 24 hours. Recheck the source, library, blocked hashes, media scope and filters. Only the current site configuration may supply new observations, previews or file names. No cached action or automatic grab is permitted. |
| REQ-IDX-146 | Keep source, size, age, availability, title and file filters local. File names require a separate opt-in. Disable previews and writes when the catalog is off. Continue expiration. |
| REQ-IDX-147 | Parse the full base MIME type without parameters. Refuse contradictory schemes, mismatched hashes and unsupported payloads in both feeds and searches. Label recognizable bitmagnet estimates and leave verified availability unknown. Use only an operator-supplied Torznab endpoint. |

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
| 11 | Score is less than 0 | Drop |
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
| REQ-IDX-100 | A flag rule must compare flags without a difference between uppercase and lowercase. |
| REQ-IDX-101 | A disabled rule or option must have no effect on the score. The `quality` and `codec` filters of the search routes still accept the name of a disabled option. |
| REQ-IDX-102 | The first enabled quality option that matches must set the quality modifier, unless the quality preference is an empty list. |
| REQ-IDX-103 | The first enabled codec option that matches must set the codec modifier, unless the codec preference is an empty list. |
| REQ-IDX-104 | A rejected language in the title must subtract 10000. |
| REQ-IDX-105 | One or more preferred languages in the title must add 100 one time. |
| REQ-IDX-106 | The recency bonus must decrease in a straight line to 0 at `recency_decay_days`. A result with an unknown age must get no bonus. |
| REQ-IDX-107 | The app must return only results with a score of 0 or more. |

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
5. The smaller size first.

Quality comes before score. A higher score cannot move an `hd` result before a `fullhd` result.

The [downloads](downloads.md) domain uses the first result of this list for an automatic download, subject to its own checks.

### Score preview

`POST /api/v1/indexers/scoring/preview` scores one title that the client supplies. It returns the total and one entry for each rule. The preview uses -10000000 for a failed quality, codec, or seeder check. It reports a rule that is in no rule set. It counts a rule one time, also when two rule sets have the rule. It does not check size, relevance, or year.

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

The legacy session code is separate from managed search, feed and diagnostic reads. The latter stop on a confirmed challenge. The following steps apply only to callers of the legacy session code.

1. `CloudflareSession` (`miramedia/cloudflare/session.py`) requests the page with `curl_cffi`. It uses a browser profile, the cached cookies, and the cached user agent.
2. If the answer is a challenge or an HTTP error, the site calls the solver for the same URL. `ext` calls the solver only for a challenge. `1337x` does the same for its detail pages.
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
| REQ-IDX-119 | The app must stop solves for a domain for 600 seconds after 3 consecutive failures. After the pause, one more failure must start the pause again, until a solve succeeds. |
| REQ-IDX-120 | One process must run at most `MIRAMEDIA_CHROMIUM_CONCURRENCY` solves with the `native` or `remote` solver at the same time. The default is 1, and a lower value becomes 1. The warm-up at startup does not count. |
| REQ-IDX-121 | The app must restart its local browser after `MIRAMEDIA_BYPASS_MAX_FETCHES` navigations. The default is 25, and a value of 0 or less disables the restart. For a remote browser, the app opens a new connection and does not restart the browser. |
| REQ-IDX-122 | The app must stop only the browser processes that it started, unless `MIRAMEDIA_CHROMIUM_NUKE` is `1`. |
| REQ-IDX-123 | A failure of an external solver must give no result. The bypass must catch an error that the solver raises. |
| REQ-IDX-124 | A solve that returns no HTML must count as a failure. For the `native` and `remote` solvers, a page with an empty body must also count as a failure. |
| REQ-IDX-134 | An unknown solver name or an invalid remote endpoint must give an error. The app must not start a local browser in its place. |
| REQ-IDX-135 | The app must use a change of the `[cloudflare]` settings without a restart. A change of the solver, the endpoint, or the browser path must close the old browser. |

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
| GET | `/api/v1/indexers/sites/{site_id}/mirrors/health` | Superuser | Give the failures of each mirror since the process started. |
| GET | `/api/v1/indexers/sites/{site_id}/test/stream` | Superuser | Test a site and stream the progress. |
| POST | `/api/v1/indexers/sites/{site_id}/health/review` | Superuser | Accept the displayed parser revision for one operation. Returns 204 on success or 409 after a concurrent change. |
| POST | `/api/v1/indexers/scoring/preview` | Superuser | Score one title. |

The test stream uses server-sent events:

| Event | Data |
|---|---|
| `status` | `message` |
| `result` | `success`, `message`, `cloudflare_detected`, `cloudflare_solved`, `result_count`, `reason`, `report` |
| `done` | Empty object |

The preview body has `title`, `flags`, `seeders` (default 1), and `age_days` (default 0). The answer has `total` and `breakdown`. Each breakdown entry has `rule`, `matched`, `delta`, and `reason`.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `purge_old_indexer_query_results_task` | `background` | `15 3 * * *` | Delete old rows of `indexer_query_result`. | It skips rows that an unresolved acquisition still needs. |
| `reclaim_stale_queued_imports_task` | `background` | Every 10 minutes | Run acquisition reconciliation, health cleanup, catalog expiry and optional reclassification. | Match attempt IDs, lease owners and classifier revisions. |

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
| `[indexers.jackett] url` | `http://localhost:9117` | Address of the server. |
| `[indexers.jackett] api_key` | Empty | API key of the server. |
| `[indexers.jackett] indexers` | `["all"]` | Names of the Jackett indexers to search. |
| `[indexers.native] enabled` | false | Enables the native backend. The example file sets true. |
| `[indexers.native] max_concurrent_searches` | 5 | Sites that one query searches at the same time. |
| `[indexers.native] release_catalog` | false | Retain recent public matches. |
| `[indexers.native] catalog_file_names` | false | Keep optional file-name evidence for eligible records. |

The app ignores the removed keys `disabled_sites` and `custom_torznab_sites` of `[indexers.native]`. The site list in the database replaces them.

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
- The health button opens search and latest activity, holds, manual tests, recovery times and a comparison of the current and last working response. The list warns about a custom source that shares an origin with a built-in site.
- Bulk actions enable or disable the selected sites.
- Row actions are Test, Edit, Manage Mirrors, and Delete. Delete is only for custom sites.
- The add dialog creates a custom Torznab site. It uses the categories 5000 and 2000.
- The edit dialog changes the active URL, the priority, and the enabled value. For a custom site, it also changes the name, the supported kinds, and, when the bypass is enabled, the Cloudflare switch.

The dialog `web/src/components/providers/manage-urls-dialog.tsx` manages mirrors. The user can change the order, enable or disable a mirror, select the active mirror, and add a mirror. The user can delete only user mirrors. A mirror that fails has a mark with the number of failures. Save sends one request with the full list.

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
| A site does not finish in time | The site returns no results. A stop signal blocks new requests. The active read has a bounded lease. |
| A mirror fails | The search tries the next mirror. |
| A non-native backend fails 3 times | The search skips the backend for 300 seconds. |
| A challenge does not clear | Stop access and apply the site hold. Earlier useful results remain available. |
| Chromium is not installed | The log shows one hint. Protected requests fail. |
| The app restarts | Process caches reset. Site holds, origin limits and pending jobs survive. |
| The client closes a site test | The app cancels the task. The reader stops before the next request. A cancelled test cannot report success. |

These statements are always true:

- `available_urls` is equal to the enabled mirrors after each write through the repository.
- A mirror preference changes the order only. It never removes a mirror.
- The app does not hold a database connection during the network requests of a search that does not stream.
- Each circuit breaker, session cache, backend cache, and mirror failure count belongs to one process.

`miramedia/indexers/metrics.py` has the counters `indexer_site_searches` and `indexer_mirror_failures`. The first counter accepts the fixed labels in `OUTCOMES` only. This includes separate outcomes for saturation, access failures, cache hits and valid empty results. All custom sites use the label `custom`.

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
| Site test and health | `tests/test_indexer_site_test.py`, `tests/test_indexer_health.py`, `tests/test_indexer_contracts.py`, `web/e2e/indexer-health.spec.ts` |
| Qualification and replay | `tests/test_indexer_replay.py`, `tests/test_indexer_site_qualification.py`, `tests/test_bitmagnet_compatibility.py`, `web/e2e/indexer-fixtures.spec.ts` |
| Public release catalog | `tests/test_release_identity.py`, `tests/test_release_catalog.py`, `tests/test_release_preview.py`, `tests/test_release_filters.py`, `web/e2e/release-preview.spec.ts` |
| Access and migration | `tests/test_indexer_result_source.py`, `tests/test_indexer_migration.py` |
| Release age | `tests/test_indexer_age.py` |
| Site parsers | `tests/test_indexer_site_parsing.py`, `tests/test_ext_parsing.py`, `tests/test_torrentdownloads_parsing.py`, `tests/test_indexer_site_knaben.py`, `tests/test_indexer_site_nekobt.py`, `tests/test_indexer_site_showrss.py`, `tests/test_indexer_site_subsplease.py`, `tests/test_indexer_site_tokyotosho.py`, `tests/test_indexer_site_torrentdownload.py`, `tests/test_indexer_site_torrentscsv.py`, `tests/test_indexer_site_uindex.py` |
| Size and seeders | `tests/test_indexer_parse_size.py`, `tests/test_indexer_seeders.py`, `tests/test_indexer_result_seeders_contract.py`, `tests/integration/test_indexer_query_result_seeders.py` |
| Prowlarr, Jackett, Torznab | `tests/test_prowlarr.py`, `tests/test_indexer_backend_failures.py`, `tests/test_jackett_log_redaction.py`, `tests/test_torznab_mixin.py` |
| Log redaction | `tests/test_indexer_log_redaction.py` |
| Cloudflare | `tests/test_cloudflare_session.py`, `tests/test_cloudflare_solvers.py`, `tests/test_cloudflare_state.py` |
| Purge task | `tests/test_scheduler_maintenance_tasks.py` |
| Web | `web/src/lib/indexers.test.ts`, `web/src/hooks/use-indexer-sites.test.tsx`, `web/e2e/settings.spec.ts` |

Test gaps:

- No test runs the browser solve against a real challenge.
- Continuous integration uses synthetic examples. An authorized live read can detect a changed layout without an extra provider request.

## Known gaps

### Limits

- A successful capabilities request cannot verify the contents or availability of a release.
- The Jackett name list has no field in the settings page.

### Not verified

- Live metadata checks cover only the sample in the qualification report. Real payloads, a production database and an owner-operated bitmagnet service were outside that trial.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|

Open questions:

- Must the live search stream also explain its decisions?
- Must priority change the order of equal results, or is the start order sufficient?
