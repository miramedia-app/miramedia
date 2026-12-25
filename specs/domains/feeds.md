# Release feeds

| | |
|---|---|
| Status | Shipped, off by default. It records decisions. With a second switch, a match starts the automatic search of the title. |
| Code | `miramedia/feeds/`, `miramedia/scheduler_tasks/feeds.py` |
| API prefix | `/api/v1/feeds` |
| Baseline | Version 1.2.0 |

## Purpose

Release feeds read the newest releases from the configured indexers. MiraMedia compares each release with the library and records a decision. The operator can see these decisions, and can let a match start the automatic search at once.

## Scope and ownership

This domain owns:

- The poller, the parser, the match with the library, and the decision gates in `miramedia/feeds/`.
- The tables `feed_source` and `feed_item`.
- The task `observe_release_feeds_task`.
- The read routes in `miramedia/feeds/router.py`.

This domain does not own:

| Part | Owner |
|---|---|
| Indexer configuration, Torznab parsing helpers, and scoring | [Indexers](indexers.md) |
| Blocked releases, destination checks, and all downloads | [Downloads](downloads.md) |
| Shows, movies, skip flags, and continuous download | [Library](library.md) |
| The task runtime | [Background jobs](../background-jobs.md) |
| The metrics endpoint and the log page | [System](system.md) |

## Concepts

| Term | Meaning |
|---|---|
| Feed source | One indexer endpoint that the poller reads. |
| Backend | The type of a source: `jackett`, `prowlarr`, `torznab`, or `native`. |
| Feed item | One stored observation of a release. |
| Observation | The match, the score, and the decision for one release. |
| Bind | The match of a release with exactly one show or movie. |
| Gate | One check that can end the evaluation with a decision. |
| Decision | The recorded result, for example `would_grab`. |
| Lease | A time-limited claim of one worker on one source. |
| Watermark | The newest publication date and the last GUID that a source returned. |
| Hold | A failed poll. The source waits before the next try. |
| Would grab | All gates passed. The dashboard calls it a match. |

## Data model

The models are in `miramedia/feeds/models.py`.

### Table `feed_source`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Identifier | Primary key |
| `backend` | string, 32 | `jackett`, `prowlarr`, `torznab`, or `native` | Not null, unique with `indexer_key` (`uq_feed_source_backend_indexer`) |
| `indexer_key` | string, 128 | Jackett indexer name, Prowlarr indexer ID, or `indexer_site` ID | Not null |
| `name` | string, 255 | Name of the indexer for the dashboard | Nullable |
| `protocol` | string, 16 | `torznab`, `newznab`, or `native` | Not null, default `torznab` |
| `enabled` | boolean | The poller can claim the source | Default true |
| `watermark_pub_date` | timestamp with time zone | Newest publication date that the source returned | Nullable |
| `watermark_guid` | string, 512 | Last GUID that the source returned | Nullable |
| `lease_owner` | string, 64 | Process ID and a random part of the worker | Nullable |
| `lease_until` | timestamp with time zone | End of the lease | Nullable, index `ix_feed_source_lease_until` |
| `consecutive_failures` | integer | Failed polls since the last success | Default 0 |
| `last_success_at` | timestamp with time zone | Last successful poll | Nullable |
| `next_poll_at` | timestamp with time zone | Earliest time of the next poll | Nullable |
| `last_error` | text | Reason of the last hold, at most 500 characters | Nullable |
| `created_at` | timestamp with time zone | Time of the row | Default now |
| `updated_at` | timestamp with time zone | Last change | Default now |

The table has no state column. The state comes from the other columns:

| State | Condition | Allowed next states | Who changes it |
|---|---|---|---|
| Disabled | `enabled` is false | Due | The source sync |
| Due | Enabled, no active lease, `next_poll_at` is null or in the past | Leased, disabled | The passage of time |
| Leased | `lease_until` is in the future | Waiting, due | The claim |
| Waiting | `next_poll_at` is in the future | Due, disabled | The result of a poll. After a failure the source is in a hold. |

### Table `feed_item`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Identifier | Primary key |
| `source_id` | UUID | The feed source | Foreign key to `feed_source`, `ON DELETE CASCADE` |
| `provider_guid` | string, 512 | GUID from the provider | Nullable, partial unique index with `source_id` |
| `info_hash` | string, 64 | Info-hash | Nullable, partial unique index with `source_id` |
| `download_url_redacted` | text | Download URL after redaction | Nullable. Partial unique index of `source_id` and its MD5 value for an item without a GUID and an info-hash (`uq_feed_item_source_url`) |
| `title` | text | Release title | Not null |
| `size` | big integer | Size in bytes | Not null |
| `indexer` | string, 128 | Indexer name | Nullable |
| `usenet` | boolean | The release is a Usenet release | Default false |
| `seeders` | integer | Number of seeders | Nullable |
| `age` | integer, null | Age of a Usenet release in days | Null for a torrent or an unknown date |
| `imdb_id`, `tmdb_id`, `tvdb_id` | string, 32 | External IDs from the feed | Nullable |
| `bound_media_type` | string, 16 | `show` or `movie` | Nullable |
| `bound_media_id` | UUID | The matched title | Nullable, no foreign key |
| `decision` | string, 32 | See the next table | Not null |
| `score` | integer | Score from the evaluator | Nullable |
| `first_seen_at` | timestamp with time zone | Time of the first observation | Default now, index with `source_id` |
| `decided_at` | timestamp with time zone | Time of the decision | Default now |
| `attempt_count` | integer | Always 1. No code increases it. | Default 1 |

A decision is final. The service writes it once and never changes it.

| Decision | Meaning |
|---|---|
| `unmatched` | The release matches no title, or more than one |
| `error` | The matched title or its service was not available |
| `not_wanted` | The movie is not released yet. The gate also checks the skip flag and continuous download, but the catalog removes these titles first, so they give `unmatched`. |
| `drop_score` | The evaluator rejected the release |
| `already_have` | The movie or the episode is on disk |
| `active_download` | A torrent is linked to the movie, or to any episode of the show |
| `deny_listed` | The release has a magnet link with a blocked info-hash, or its title shows an executable file |
| `skipped_destination` | All targets of the release have a skip flag |
| `would_grab` | All gates passed |
| `seen` | Defined in `miramedia/feeds/schemas.py`. No code writes it. |

## Behavior

### Downloads

| ID | Requirement |
|---|---|
| REQ-FEED-001 | The domain must not call `download_and_link`. A download can start only from the automatic search of a title. |
| REQ-FEED-002 | The domain must never fetch the download URL of a release. |
| REQ-FEED-003 | The service must not change a show, a movie, a file row, or a torrent. The task can clear only the pause of the automatic search (REQ-FEED-056). |
| REQ-FEED-004 | The domain must not send a notification. |
| REQ-FEED-005 | The task must return without work when `[misc] release_feeds_enabled` is false. |
| REQ-FEED-055 | When `[misc] release_feeds_start_downloads` is on, the task must start the automatic search of each title with a new `would_grab` item, after the poll results are stored. For a show it must limit the search to the seasons of the release. When the key is off, no search must start. |
| REQ-FEED-056 | Before that search, the task must clear the pause that follows a search with only blocked releases, because the feed shows a new release. |
| REQ-FEED-057 | A failed search of one title must not stop the searches of the other titles. |

The search applies all rules of an automatic download. It selects the best release that it finds, which is not always the release of the feed. A crash loses only the early start, because the scheduled search finds the title later. Feeds start no quality upgrade.

### Source sync

Each run first updates the list of sources from the indexer configuration.

| Backend | Sources |
|---|---|
| `jackett` | Each name in `[indexers.jackett] indexers`, without `all` |
| `prowlarr` | Each indexer that the Prowlarr API lists |
| `torznab` | Each enabled `indexer_site` row with the site type `torznab`, when the native indexer is on |
| `native` | Each enabled native site with a list of new releases (`has_latest`), when the native indexer is on: `eztv`, `showrss`, `subsplease`, `thepiratebay`, and `yts` |

| ID | Requirement |
|---|---|
| REQ-FEED-006 | The sync must create a source for each current indexer, and enable it again when it exists. |
| REQ-FEED-007 | The sync must disable each source that is not in the current source list of its backend. It must not delete it. A failed read of the Prowlarr list must keep the Prowlarr sources as they are. |
| REQ-FEED-008 | The sync must disable all sources of a backend that is off. |
| REQ-FEED-009 | The sync must not change `next_poll_at`, so that a source in a hold stays in the hold. |
| REQ-FEED-010 | A native site without a list of new releases must not become a source. |

### Claim and lease

A run claims one source at a time. The claim is a database lease, so two workers do not read the same source.

| ID | Requirement |
|---|---|
| REQ-FEED-011 | One run must poll each due source one time. It must claim no new source after a time equal to the interval. A failed source must not stop the other sources. |
| REQ-FEED-012 | A claim must select only an enabled source without an active lease, whose `next_poll_at` is null or in the past. |
| REQ-FEED-013 | A claim must take the source with the oldest `next_poll_at` first, then the oldest `last_success_at`, then the lowest ID. Null values come first. |
| REQ-FEED-014 | A claim must skip a row that another transaction holds. |
| REQ-FEED-015 | A lease must last 120 seconds. |
| REQ-FEED-016 | The service must commit the lease before it sends the feed request. The request for the Prowlarr indexer list runs before the claim. |
| REQ-FEED-017 | The service must renew the lease after a successful fetch, and at least every 30 seconds during the evaluation. When another worker took the source, it must stop and store no item. A failed fetch puts the source in a hold without a renewal. |
| REQ-FEED-018 | Only the owner of the lease can store the result of a poll. The items and the result must be one transaction. |

### Fetch

The poller asks each source for its recent releases with an empty search. For a native site it calls `latest()` of the site class with the mirror failover of a search. REQ-FEED-019 to REQ-FEED-026 apply to the other backends.

| ID | Requirement |
|---|---|
| REQ-FEED-019 | The request must use `t=search`, `extended=1`, and `limit=500`. |
| REQ-FEED-020 | The request must use the categories `2000,5000`. A `torznab` source must use the movie and TV categories of its site. |
| REQ-FEED-021 | The request must use the timeout `[indexers] timeout_seconds`. |
| REQ-FEED-053 | The request must follow a redirect only to the same host. The one permitted change of scheme or port is from HTTP to HTTPS on the standard ports. Another redirect must fail the poll. The rule applies also to the request for the Prowlarr indexer list. |
| REQ-FEED-054 | A response larger than 32 MiB must fail the poll. |
| REQ-FEED-062 | A poll must fail when the read of one response takes more than 120 seconds in total. |
| REQ-FEED-022 | The service must release the database session before the feed request, and run the request in a worker thread. |
| REQ-FEED-023 | The parser must reject XML with entity declarations. |
| REQ-FEED-024 | The parser must skip an item that has no enclosure with a `url` attribute, or no `size` element with an integer, and continue with the next item. An empty `url` value and a size of 0 must pass. |
| REQ-FEED-025 | The parser must treat an item as a Usenet release when the enclosure type is not `application/x-bittorrent`. |
| REQ-FEED-026 | The parser must replace a publication date in the future with the current time. |
| REQ-FEED-058 | A value that is too long for its column must not fail the page. A GUID longer than 512 characters must become a fingerprint. Another ID, an info-hash, or an indexer name that is too long must be empty or shortened. |

### Failures and backoff

| ID | Requirement |
|---|---|
| REQ-FEED-027 | A status other than 200, a network error, or an XML error must put the source in a hold. |
| REQ-FEED-028 | The hold after the first failure must be 60 seconds. Each further failure must double it, up to 3600 seconds. |
| REQ-FEED-029 | A hold must add 1 to `consecutive_failures`, save the reason, and clear the lease. |
| REQ-FEED-030 | An exception during a poll must roll back the observations, add 1 to `feed_poll_errors`, and put the source in a hold, if the worker still owns the lease. A cancelled poll writes no hold, so the lease must expire first. |
| REQ-FEED-031 | A success must set `consecutive_failures` to 0, clear `last_error` and the lease, and set `next_poll_at` to the current time plus half the interval, so that the next run finds the source due. |

### Age filter

| ID | Requirement |
|---|---|
| REQ-FEED-032 | The filter must drop an item whose publication date is older than `[misc] release_feeds_maxage_days`, also when it has a GUID. |
| REQ-FEED-033 | The filter must keep an item without a publication date. |
| REQ-FEED-035 | A late item inside the age window must pass, also when it is older than the watermark. |

The watermark is a record of progress. It does not remove items, because the age limit is always the stricter bound.

### Identity and duplicates

| ID | Requirement |
|---|---|
| REQ-FEED-036 | The identity of an item in a source must be its stored GUID. Without a GUID it must be the info-hash. Without both it must be the redacted download URL. |
| REQ-FEED-037 | The service must not store an item whose identity exists for the source. |
| REQ-FEED-038 | The first item must win when one page has the same identity twice. |
| REQ-FEED-039 | The service must look up existing identities in groups of at most 500. |

The three unique indexes are a second limit. When an item has a new GUID but an info-hash that exists for the source, the service evaluates the item and the insert drops it. The counters still include it.

### Bind

The service builds one catalog for each poll. The catalog has only titles without a skip flag and with continuous download on. The value on the title wins over `[misc] continuous_download`.

The service tries these keys in order and stops at the first result:

1. The IMDb ID, in movies and then in shows.
2. The TMDB ID. TMDB numbers movies and shows separately, so the service searches only shows when the release looks like TV, and only movies when it does not.
3. The TVDB ID, in shows.
4. The title of a show, when the release looks like TV and names a season.
5. The title and the year of a movie, when the release does not look like TV.

| ID | Requirement |
|---|---|
| REQ-FEED-040 | An IMDb ID that matches exactly one movie must select that movie, also when shows match. An external ID that matches more than one movie, or no movie and more than one show, must give `unmatched`. A title that matches more than one title must also give `unmatched`. |
| REQ-FEED-041 | A release that looks like TV must not match a movie by title or by TMDB ID. A release looks like TV when its name has a season or an episode, or when it has a category from 5000 to 5999. |
| REQ-FEED-042 | A movie match by title must reject a release whose title has years, when none of them is the year of the movie. A release without a year must pass, unless it matches only the part of the movie name before a colon. A movie without a year accepts each year. |
| REQ-FEED-043 | A title that is skipped, or that has continuous download off, must not match. |

### Gates

A matched release goes through these checks in order. The first check that fails gives the decision.

1. Is the title wanted, and is the movie released? `not_wanted`
2. Does the evaluator keep the release with the quality and codec preferences of the title? `drop_score`
3. Is the episode or the movie on disk? `already_have`. For a show, the check uses only the first season and the first episode of the release. A season pack never gets this decision.
4. Is a torrent linked to the movie, or to any episode of the show? `active_download`
5. Is the release blocked, or does its title show an executable file? `deny_listed`. The block check reads the info-hash from a magnet link only. A blocked release with a `.torrent` URL passes this gate.
6. Is at least one target without a skip flag? `skipped_destination`
7. All checks passed. `would_grab`

| ID | Requirement |
|---|---|
| REQ-FEED-044 | The gates must use the same evaluator as a normal search. |
| REQ-FEED-045 | A show release that passes checks 1 to 3 must get `active_download` when any episode of the show has a linked torrent. This applies to a season pack and to a single episode. |
| REQ-FEED-046 | The `drop_score` decision must store the score 0. |
| REQ-FEED-047 | The service must store the decision and the score for each new item, except an item whose info-hash exists for the source under another GUID. The score must be empty for `unmatched`, `error`, and `not_wanted`. |

### Retention

| ID | Requirement |
|---|---|
| REQ-FEED-048 | After a successful poll with at least one item that passed the age filter, the service must delete the items of that source that it first saw more than 14 days ago. Items without a date and duplicates also count for this condition. |
| REQ-FEED-049 | The service must then keep at most the 5,000 newest items of that source. |

## API

The router is `miramedia/feeds/router.py`. All routes need a superuser. They accept API tokens with the scope `ops:read`.

| Method | Path | Purpose | Response |
|---|---|---|---|
| GET | `/api/v1/feeds` | The settings, the sources with their health, the number of items for each decision, and the accuracy | `FeedOverview` |
| GET | `/api/v1/feeds/items` | One page of items, the newest first. Query: `decision`, `source_id`, `q` (1 page has at most 200 items) | `PaginatedFeedItems` |
| GET | `/api/v1/feeds/items/{item_id}/explanation` | The report of Diagnose for one stored item | `AcquisitionExplanationResponse` |

| ID | Requirement |
|---|---|
| REQ-FEED-059 | The routes must not return the stored download URL, the GUID, or the info-hash of an item. |
| REQ-FEED-060 | The accuracy must show the number of titles with a match, the number of these titles with a download that started later (`torrent_history`), and the average time between the two. It covers the stored items. |
| REQ-FEED-061 | The explanation must evaluate the stored facts with the rules of today. It must not send a request to an indexer. An item without a matched title must give 404. |

The feed does not store the indexer flags, so a flag rule never matches in the explanation.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `observe_release_feeds_task` | background | `*/N * * * *`, N is `[misc] release_feeds_poll_interval_minutes`, at least 1. For 60 or more the schedule is `0 */H * * *`, H is N divided by 60, rounded down. | Sync the sources, poll each due source, and optionally start searches | The identity of an item is unique in its source, and an expired lease frees the source |

The task exists in the schedule also when the domain is off. It then returns at once.

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[misc] release_feeds_enabled` | `false` | Turns the task on |
| `[misc] release_feeds_poll_interval_minutes` | `15` | Minutes between two runs. The minimum is 1. |
| `[misc] release_feeds_maxage_days` | `2` | Age limit for items with a date. The minimum is 1. |
| `[misc] release_feeds_start_downloads` | `false` | A match starts the automatic search of the title |

The domain also reads these keys of other domains: `[misc] continuous_download`, `[indexers] timeout_seconds`, and the sections `[indexers.jackett]`, `[indexers.prowlarr]`, and `[indexers.native]`. See [Configuration](../configuration.md).

The Settings page has these keys on the tab Indexers, in the card "Release Feeds". A change applies without a restart.

## User interface

The tab "Release Feeds" of the Status page (`feeds-panel.tsx`) shows the accuracy, each source with its health, and the list of releases. The list has a search and a filter for the decision. The score of a release with a title opens the explanation.

An operator can also read these places:

- The log page shows the entries `feed_decision`, `feed_poll_ok`, `feed_poll_hold`, `feed_poll_abandoned`, `feed_poll_failed`, and `feed_search_started`.
- `GET /api/v1/metrics` has the counters `feed_items_seen`, `feed_items_unmatched`, `feed_would_grab`, and `feed_poll_errors`.

The guide is `web/content/docs/configuration/release-feeds.mdx`.

## Failure handling and invariants

These rules must stay true:

- A feed item is never a download. Only the automatic search of a title can start one.
- A lease is saved before the feed request, and no database transaction stays open during the feed request.
- A worker that lost its lease cannot change the `feed_source` row.
- The service redacts each download URL before it stores the item.

| Event | Result |
|---|---|
| A source answers with an error or bad XML | The source goes into a hold. The run continues with the next source. |
| An `indexer_site` row is gone | The source goes into a hold with the reason `site missing`. |
| A worker crashes after the claim | The lease ends after 120 seconds. Another run can claim the source. |
| The fetch takes longer than the lease and another worker claims the source | The first worker stops with `feed_poll_abandoned`. |
| A crash after the poll and before a search | The scheduled search finds the title later. |
| One item cannot be parsed | The parser logs it and continues. |
| The evaluation raises an exception | No item of the page is stored. The source goes into a hold. |
| The task fails | `observe_release_feeds` rolls back and logs the error. The next scheduled run starts again. |

## Security

- `redact_download_url` in `miramedia/feeds/redact.py` runs before a URL is stored.
- It keeps the scheme and the host and replaces the rest with a SHA-256 fingerprint. The fingerprint ignores the user information and the values of known key parameters, so that a new key does not make a new item.
- `redact_provider_guid` replaces a GUID that has one of the characters `/`, `?`, `=`, or `%` with a fingerprint.
- It reduces a magnet link to its info-hash. It replaces a URL with another scheme, or without a host, with `<redacted>`.
- A network error, a parser error, and an exception during a poll store only the exception class. An HTTP error stores only the status code.
- The Prowlarr key goes in the header `X-Api-Key`.
- The XML parser comes from `miramedia/xml_safety.py`. See [Security](../security.md).
- The feed URLs come from the configuration of a superuser. A local Jackett or Prowlarr is a normal setup.

| ID | Requirement |
|---|---|
| REQ-FEED-050 | The service must store only the scheme, the host, and a fingerprint of a download URL. |
| REQ-FEED-051 | `last_error` must hold the exception class or the HTTP status only. |
| REQ-FEED-052 | A GUID that is a URL or a magnet link must be stored and logged as a fingerprint. |

## Tests

| Topic | Files |
|---|---|
| Bind | `tests/test_feed_bind.py` |
| Watermark and age filter | `tests/test_feed_cursor.py` |
| Parser and redaction | `tests/test_feed_envelope.py` |
| Claims, backoff, identities, and inserts | `tests/test_feed_repository.py`, `tests/integration/test_feeds_repository.py` |
| Source sync, poll flow, holds, and duplicates | `tests/test_feed_service.py` |
| Schedule and default | `tests/test_feed_scheduler.py` |
| Migration of `next_poll_at` | `tests/test_feed_retry_migration.py` |

The routes and the accuracy: `tests/integration/test_feeds_repository.py`. The dashboard tab: `feeds-panel.test.tsx`.

Gaps in the tests:

- No test file covers `evaluate_observe_gates` on its own. `tests/test_feed_service.py` covers `unmatched` and `would_grab`.

## Known gaps

### Limits

- Only five native sites have a list of new releases.
- The poller reads one page of at most 500 items. It does not read older pages after a gap.
- A decision is never evaluated again when the library changes. The explanation shows the result with the present rules.
- Rows from before the redaction fix keep the original URL and GUID until the cleanup of 14 days. Rows of a source that is off stay. The redaction does not detect a credential in a host name, a title, or an opaque GUID (`miramedia/feeds/redact.py`).
- `latest()` of showRSS treats malformed XML as an empty list.

## Future direction

No planned work.
