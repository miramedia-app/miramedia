# HTTP API

| | |
|---|---|
| Status | Shipped |
| Code | `miramedia/main.py`, `miramedia/core/router.py`, `miramedia/core/schemas.py`, `miramedia/exceptions.py`, `miramedia/pagination.py`, `miramedia/rate_limit.py`, `web/public/openapi.json`, `web/src/lib/api/` |
| API prefix | `/api/v1` |
| Baseline | Version 1.2.0. 185 paths and 216 operations in the schema. |

## Purpose

This spec states the rules that all HTTP routes share. It also documents the core routes in full. A domain spec documents the other routes of its domain. The web app is the main client. Scripts can use a personal API token on some routes. Bazarr uses a separate compatible surface outside `/api/v1`.

## Base path and router composition

`miramedia/main.py` creates one `FastAPI` app and one `APIRouter` with the prefix `/api/v1`. Each domain adds its router to this router. The app adds `/api/v1` routes before the static frontend at `/`, because the frontend mount matches every path.

`BASE_PATH` sets the ASGI root path for an install behind a path prefix. The frontend build needs the same value. The container health check still calls `/api/v1/health` without the prefix.

| ID | Requirement |
|---|---|
| REQ-API-001 | Every route in the public schema must start with `/api/v1`. |
| REQ-API-002 | The static frontend must be mounted after all API routes. |
| REQ-API-003 | Collection routes must have no trailing slash. A request under `/api/` with a trailing slash must get HTTP 307 to the path without the slash when that path matches a route. |
| REQ-API-004 | The redirect must keep the query string. |
| REQ-API-005 | A feature flag must not change the set of mounted routers. A disabled feature must answer at request time. |

## Route groups

The counts come from `web/public/openapi.json`. "Paths" counts each path once. "Operations" counts each method.

| Group | Paths | Operations | Base access | Owner spec |
|---|---|---|---|---|
| `/api/v1/auth` | 13 | 14 | Mixed, mainly public | [Auth](domains/auth.md) |
| `/api/v1/dashboard` | 1 | 1 | user | This spec |
| `/api/v1/diagnostics` | 7 | 7 | superuser | [System](domains/system.md) |
| `/api/v1/encode` | 12 | 13 | superuser | [Encode](domains/encode.md) |
| `/api/v1/episodes` | 3 | 3 | user | [Library](domains/library.md) |
| `/api/v1/events` | 1 | 1 | user | [Notifications and events](domains/notifications-and-events.md) |
| `/api/v1/features` | 1 | 1 | public | This spec |
| `/api/v1/health` | 2 | 2 | public and superuser | This spec |
| `/api/v1/imports` | 9 | 9 | user, set per route | [Imports](domains/imports.md) |
| `/api/v1/indexers` | 4 | 7 | superuser | [Indexers](domains/indexers.md) |
| `/api/v1/movies` | 20 | 22 | user | [Library](domains/library.md) |
| `/api/v1/notifications` | 5 | 6 | superuser | [Notifications and events](domains/notifications-and-events.md) |
| `/api/v1/ops` | 1 | 1 | superuser | [System](domains/system.md) |
| `/api/v1/playback` | 8 | 12 | user | [Streaming and playback](domains/streaming-and-playback.md) |
| `/api/v1/prune` | 3 | 3 | superuser | [Prune](domains/prune.md) |
| `/api/v1/requests` | 5 | 8 | user | [Requests](domains/requests.md) |
| `/api/v1/seasons` | 4 | 5 | user | [Library](domains/library.md) |
| `/api/v1/shows` | 18 | 20 | user | [Library](domains/library.md) |
| `/api/v1/static` | 1 | 1 | public | This spec |
| `/api/v1/streams` | 10 | 10 | user | [Streaming and playback](domains/streaming-and-playback.md) |
| `/api/v1/subtitles` | 9 | 11 | user | [Subtitles](domains/subtitles.md) |
| `/api/v1/system` | 11 | 14 | superuser, except the version route | Settings paths (6): [configuration](configuration.md). Log and update paths (5): [system](domains/system.md). |
| `/api/v1/torrents` | 22 | 23 | user | [Downloads](domains/downloads.md) |
| `/api/v1/users` | 9 | 13 | Set per route | [Auth](domains/auth.md) |
| `/api/v1/watchlists` | 6 | 9 | user | [Watchlists](domains/watchlists.md) |

"Base access" is the dependency of the whole router. Many write routes in a user group add `current_superuser`. The domain specs give the access of each route.

### Routes outside the schema

These routes work, but `include_in_schema` is false for them. The generated client and the API reference page do not contain them.

| Method | Path | Access | Purpose | Owner spec |
|---|---|---|---|---|
| GET | `/api/v1/metrics` | superuser, or public when `[misc] metrics_public` is true | Prometheus metrics | [System](domains/system.md) |
| POST | `/api/v1/analytics/vitals` | public | Browser performance values | [System](domains/system.md) |
| GET | `/api/v1/analytics/budgets` | public | Browser performance limits | [System](domains/system.md) |
| POST | `/api/v1/torrents/{torrent_id}/import` | superuser | Import plan. It runs the import when `dry_run=false`. | [Downloads](domains/downloads.md) |
| Several | `/sonarr/api/v3`, `/sonarr/api` | Shim key | Sonarr compatible surface for Bazarr | [Subtitles](domains/subtitles.md) |
| Several | `/radarr/api/v3`, `/radarr/api` | Shim key | Radarr compatible surface for Bazarr | [Subtitles](domains/subtitles.md) |

The FastAPI schema route `/openapi.json` is public. The Swagger and ReDoc pages are off.

| ID | Requirement |
|---|---|
| REQ-API-010 | A shim route must require the configured key in the `apikey` query parameter or the `X-Api-Key` header. |
| REQ-API-011 | The shim must answer HTTP 401 to all requests when no key is configured. |
| REQ-API-012 | A request with a valid key for an unknown shim path must get a JSON 404. It must not get the frontend page. A path with a trailing slash first gets HTTP 307 to the path without the slash. |
| REQ-API-013 | The metrics route must require a superuser by default. |

## Authentication on routes

The API accepts three credentials. [Auth](domains/auth.md) describes how a user gets and revokes them.

| Credential | How the client sends it | Notes |
|---|---|---|
| Session cookie | Cookie `fastapiusersauth` | The web app uses it. |
| Session bearer token | `Authorization: Bearer <JWT>` | From `/api/v1/auth/jwt/login`. It has the same rights as the cookie. |
| Personal API token | `Authorization: Bearer mm_...` | Limited by its scopes and by the rights of its owner. |

The dependency tries the bearer JWT, then the cookie, then the API token. The first credential that gives a user wins.

### Access levels

| Dependency | Accepts | Rejects with |
|---|---|---|
| None | Everyone | Not applicable |
| `current_active_user` | Active and verified user, all credentials | 401 without a valid user. 403 for an unverified user. |
| `current_superuser` | Same, and the user must be a superuser | 401 or 403 |
| `current_interactive_user` | Active and verified user with a cookie or a JWT | 401 for an API token |
| `current_user_allow_unverified` | Active user with or without verification | 401 |
| `current_superuser_allow_unverified` | Active superuser with or without verification | 401 or 403 |
| `require_can_add_media` | Superuser. While requests are enabled, a regular user gets 403 from the direct add routes. | 403 |

Requests to someone else's object can answer 404 instead of 403. The domain specs state where.

### Scopes of API tokens

A handler declares its scope with the `token_scope` decorator. A token needs the scope and its owner must pass the access level.

| Scope | Handlers | Routes |
|---|---|---|
| `library:read` | 1 | `GET /api/v1/movies` |
| `library:write` | 8 | `POST /api/v1/encode/scan`, `POST /api/v1/encode/queue/pause`, `POST /api/v1/encode/queue/resume`, `POST /api/v1/encode/jobs/{job_id}/cancel`, `POST /api/v1/encode/jobs/{job_id}/retry`, `POST /api/v1/encode/previews`, `POST /api/v1/encode/previews/{preview_id}/cancel`, `POST /api/v1/prune/run` |
| `downloads:write` | 3 | `POST /api/v1/torrents/download`, `DELETE /api/v1/torrents/blocks/{info_hash}`, `DELETE /api/v1/imports/ignored/{ignored_id}` |
| `ops:read` | 8 | `GET /api/v1/encode/jobs`, `GET /api/v1/encode/jobs/{job_id}`, `GET /api/v1/encode/status`, `GET /api/v1/encode/previews`, `GET /api/v1/encode/previews/{preview_id}`, `GET /api/v1/encode/previews/{preview_id}/items`, `GET /api/v1/prune/preview`, `GET /api/v1/prune/runs` |
| `playback:write` | 0 | None |
| `settings:write` | 0 | None |

| ID | Requirement |
|---|---|
| REQ-API-020 | A route that needs a user must reject an API token with HTTP 403 when its handler declares no scope or declares `TOKEN_SCOPE_SESSION`. The detail is "This route does not accept API tokens". A route that uses `current_interactive_user` does not read API tokens and gives HTTP 401 instead. |
| REQ-API-021 | A token without the declared scope must get HTTP 403 with the detail "Missing required scope". |
| REQ-API-022 | An unknown scope that is stored on a token must grant nothing. |
| REQ-API-023 | A session credential must skip the scope check. |
| REQ-API-024 | A new route must declare a scope before API tokens can use it. |

## Error model

A handled error has a JSON object with `detail`. The value is a string for domain errors and most HTTP errors. It is a list of field errors for request validation.

```json
{ "detail": "The metadata provider is currently unreachable." }
```

`register_exception_handlers` in `miramedia/exceptions.py` maps these exceptions:

| Exception | Status | Detail |
|---|---|---|
| `BadRequestError` | 400 | Message |
| `UnauthorizedError` | 401 | Message |
| `ForbiddenError` | 403 | Message |
| `NotFoundError` | 404 | Message |
| `MediaAlreadyExistsError`, `ConflictError`, `MediaSkippedError` | 409 | Message |
| `IntegrityError`, `UniqueViolation` | 409 | Fixed text about an existing or conflicting entity |
| `UnprocessableEntityError`, `NoVideoFilesError` | 422 | Message |
| `UnsafeTorrentTitleError` | 422 | Fixed text |
| `InvalidConfigError` | 500 | Message |
| `MetadataProviderUnavailableError` | 503 | Message |

Other status codes that routes use:

| Status | Use |
|---|---|
| 201 | A route created an object. |
| 202 | A route accepted work for a background task. |
| 204 | Success without a body. |
| 206, 416 | Range answers of file routes. |
| 307 | Redirect to the path without a trailing slash. |
| 422 | Also FastAPI validation of the path, the query, and the body. |
| 429 | Too many requests. |
| 503 | Also a disabled feature. The detail names the feature. |

| ID | Requirement |
|---|---|
| REQ-API-030 | Each exception in the table must give the status in its row when it reaches the app. |
| REQ-API-031 | An `IntegrityError` or `UniqueViolation` that reaches the app before the response starts must give HTTP 409 without the database text. An error in the last commit of the request session comes after the response, so the client does not see it. |
| REQ-API-032 | A route of a disabled feature that uses a feature dependency must give HTTP 503. Another check can answer first. The watchlist, playback, and stream routes check the user first. The movie file route also looks up the movie first. The request routes check the feature first. |
| REQ-API-033 | A 404 on an API path must never return the frontend page. This needs an export without `404.html`. The `Dockerfile` deletes that file. With the file, an unknown API path gets that page with HTTP 404. |
| REQ-API-034 | An unexpected exception must give HTTP 500 without the exception text. |

The app has its own handler for status 404, because the frontend needs a page for unknown routes. This handler also receives each `HTTPException` with status 404. On `/api/` paths it answers with the plain text "Not Found" and drops the detail. `NotFoundError` has its own handler and keeps its JSON detail. Use `NotFoundError` when the client needs the reason.

An unexpected exception also gives plain text, "Internal Server Error". A client must not assume that every error body is JSON. The web client accepts both forms.

## Pagination

Most lists use `limit` and `offset`. Two response shapes exist.

| Shape | Total | Routes |
|---|---|---|
| JSON array | `X-Total-Count` header | `/api/v1/shows`, `/api/v1/movies`, `/api/v1/requests`, `/api/v1/torrents` when `limit` is set |
| Object with `items`, `total`, `offset`, `limit` | `total` field | `/api/v1/imports`, `/api/v1/system/logs`, `/api/v1/encode/jobs`, `/api/v1/diagnostics/storage/files`, `/api/v1/torrents/integrity/mismatches` |

The last two object lists also have `next_offset`. Encode previews and preview items also use `limit` and `offset`. See [encode](domains/encode.md).

| Route | Default limit | Maximum limit |
|---|---|---|
| `/api/v1/shows`, `/api/v1/movies`, `/api/v1/requests` | 100 | 500 |
| `/api/v1/torrents` | None, full list from `offset` | 500 |
| `/api/v1/imports`, `/api/v1/system/logs`, `/api/v1/encode/jobs` | 50 | 200 |
| `/api/v1/encode/previews` | 20 | 20 |
| `/api/v1/encode/previews/{preview_id}/items` | 50 | 200 |
| `/api/v1/diagnostics/storage/files`, `/api/v1/torrents/integrity/mismatches` | 50 | 100 |
| `/api/v1/prune/runs` | 10 | 100 |
| `/api/v1/prune/preview` | 50 | 500 |
| `/api/v1/playback/continue` | 20 | 50 |
| `/api/v1/playback/watch-next` | 20 | 200 |

`miramedia/pagination.py` has helpers for a cursor. The cursor is URL-safe Base64 of a JSON object without padding. Only `/api/v1/torrents` uses it. The cursor holds `created_at` and `id` of the last row. The route returns the next cursor in `X-Next-Cursor`.

| ID | Requirement |
|---|---|
| REQ-API-040 | A limit outside its range must give HTTP 422. |
| REQ-API-041 | `offset` must be 0 or more. |
| REQ-API-042 | The total must count the rows after filters and before pagination. |
| REQ-API-043 | The CORS setup must expose `X-Total-Count` to browser code from another origin. |
| REQ-API-044 | An invalid torrent cursor must give HTTP 400 when `limit` is set. Without `limit`, the route ignores the cursor. |
| REQ-API-045 | A torrent request with `limit` and a cursor must ignore `offset`. |
| REQ-API-046 | A torrent request without `limit` must return all torrents from `offset` to the end, and no `X-Total-Count`. The default `offset` of 0 gives the full list. |

## Filters and sorting

The show and movie lists set the pattern:

- `q` is a text search. It matches a part of the name without case.
- A repeated parameter forms a list, for example `genre=Drama&genre=Comedy`. Values of one parameter combine with OR.
- Different parameters combine with AND.
- A parameter with the prefix `exclude_` removes rows, for example `exclude_genre`.
- `status` is the public name of the state filter.
- `sort` is one string with a field and a direction.

| `sort` value | Order |
|---|---|
| `name-desc` | Name, descending |
| `year-desc`, `year-asc` | Year, then name. Empty years are last. |
| `rating-desc`, `rating-asc` | Rating, then name. Empty ratings are last. |
| Any other value | Name, ascending |

| ID | Requirement |
|---|---|
| REQ-API-050 | An unknown `sort` value on shows and movies must give the default order. It must not fail. |
| REQ-API-051 | An exclude filter on year or genre must keep rows with an empty value. |

Other lists have fewer filters. The torrent list has no filter and no sort parameter. The log list uses `search` instead of `q`.

## Rate limits

`SlidingWindowLimiter` in `miramedia/rate_limit.py` counts requests in the memory of one process. [Security](security.md) describes this method.

| Routes | Limit | Key |
|---|---|---|
| `/api/v1/auth/jwt/login`, `/api/v1/auth/cookie/login` | 10 in 60 seconds, shared by both routes | Client address, and also the account name |
| `POST /api/v1/auth/setup` | 10 in 60 seconds | Client address |
| `/api/v1/auth/forgot-password`, `/api/v1/auth/reset-password` | 5 in 300 seconds per route | Client address, and also the email when the body has one |
| `/api/v1/auth/register` | 5 in 3600 seconds | Client address, and also the email |
| `/api/v1/auth/request-verify-token`, `/api/v1/auth/verify` | 5 in 900 seconds per route | Client address. The token request also uses the email. |
| `/api/v1/system/settings/integrations/{integration}/test` | 5 in 60 seconds | User |
| Shim routes with a wrong key | 30 in 60 seconds | Client address |
| `/api/v1/analytics/vitals` | 60 in 60 seconds, from `MIRAMEDIA_VITALS_RATE_LIMIT_PER_MIN` | Client address |
| `/api/v1/torrents/acquisition-explanations` | One running request | User |

| ID | Requirement |
|---|---|
| REQ-API-060 | A request over a sliding window limit must give HTTP 429 with a `Retry-After` header of at least 1 second. |
| REQ-API-061 | An auth limit and the limit of the shim must be divided by the number of web workers, with a minimum of 1 request. |
| REQ-API-062 | A limiter must hold at most 10,000 keys. |

The vitals and acquisition limits do not use `SlidingWindowLimiter`. They send no `Retry-After` header.

## Server-sent events

| Path | Access | Events |
|---|---|---|
| `/api/v1/events/stream` | user | `ready`, then live events. See [notifications and events](domains/notifications-and-events.md). |
| `/api/v1/torrents/search/stream` | superuser | `results` per source, then `done`. See [downloads](domains/downloads.md). |
| `/api/v1/indexers/sites/{site_id}/test/stream` | superuser | `status`, then `result`, then `done`. See [indexers](domains/indexers.md). |

| ID | Requirement |
|---|---|
| REQ-API-070 | A stream must use the media type `text/event-stream`, a named event, and JSON data. |
| REQ-API-071 | A stream with an end must send `done` as its last event when it completes. |
| REQ-API-072 | The live event stream must send a ping each 15 seconds. |
| REQ-API-073 | A stream must stop its output and cancel its task when the client disconnects. An external call that already runs in a worker thread continues to its end. |
| REQ-API-074 | A response must not be compressed when it is an event stream. |

The browser `EventSource` cannot send an `Authorization` header, so the web app uses the session cookie. API tokens cannot open a stream.

## File and range responses

| Routes | Response | Cache |
|---|---|---|
| `/api/v1/static/image/{filename}` | Image file | `public, max-age=86400` |
| `/api/v1/streams/movies/{movie_id}`, `/api/v1/streams/episodes/{episode_id}` | Media file. `download=true` adds an attachment name. | `private, max-age=3600` |
| `/api/v1/streams/subtitles/` routes | Subtitle file | `private, no-store` |
| HLS playlist and segment routes | See [streaming and playback](domains/streaming-and-playback.md) | A complete playlist: `private, max-age=3600`. Other playlists: `no-store`. Segments: `private, no-store`. |
| `/api/v1/system/logs/export` | One JSON object per line, media type `application/x-ndjson` | None |

| ID | Requirement |
|---|---|
| REQ-API-080 | A route that sends a media file, an image, an HLS segment, or a subtitle file without conversion must accept a `Range` header. One range gives HTTP 206 with `Content-Range`. Several separate ranges give HTTP 206 as `multipart/byteranges`, with `Content-Range` in each part. An `If-Range` value that does not match gives the full file. HLS playlists, converted SRT subtitles, and the log export ignore `Range`. |
| REQ-API-081 | A range that starts after the end of the file must give HTTP 416. |
| REQ-API-082 | The image, media stream, HLS segment, and subtitle routes must resolve the path and refuse a path outside the allowed folder. |

File responses carry an `ETag`. The file response class does not check `If-None-Match`, so an unchanged file is sent again.

## Database session before slow work

A request holds one database session. A slow external call or a long response can keep a transaction open until PostgreSQL ends the connection. `release_session_before_external_io` in `miramedia/database/__init__.py` commits and returns the connection to the pool. The session can be used again after the call.

| ID | Requirement |
|---|---|
| REQ-API-090 | A route or a service must release its session before an indexer, metadata, subtitle, or torrent client call. Some paths do not follow this rule. See Known gaps. |
| REQ-API-091 | A route must release its session before it returns a long file response or an event stream. The torrent search stream and the log export do not follow this rule. See Known gaps. |
| REQ-API-092 | A failed release must be logged and must not stop the request. |

REQ-API-090 and REQ-API-091 are project rules. Known gaps lists the paths that do not follow them.

## Common headers

| Header | Direction | Meaning |
|---|---|---|
| `X-Correlation-ID` | Request and response | ID of the request in the logs. |
| `Server-Timing` | Response | Time in the app, as `app;dur=<milliseconds>`. |
| `X-Total-Count` | Response | Total of a paged array. |
| `X-Next-Cursor` | Response | Next torrent cursor. |
| `Retry-After` | Response | Seconds to wait after HTTP 429. |

Responses of 1000 bytes or more use gzip when the client accepts it. Images, video, audio, and event streams are excluded. CORS allows the origins in `[misc] cors_urls` with credentials. [Security](security.md) lists the security headers.

## Core routes

`miramedia/core/router.py` defines these routes.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/health` | public | State of the process and three sections. |
| GET | `/api/v1/health/details` | superuser | Full health data. |
| GET | `/api/v1/features` | public | Feature flags for the web app. |
| GET | `/api/v1/dashboard/summary` | user | Counts for the dashboard and the sidebar. |
| GET | `/api/v1/static/image/{filename}` | public | Posters and resized posters. |

### Health

Both routes use the same checks. The public route returns only the flags.

```json
{ "status": "ok", "db": { "ok": true }, "alembic": { "ok": true }, "cache": { "ok": true } }
```

| Section | Check | Extra data in `/api/v1/health/details` |
|---|---|---|
| `db` | `SELECT 1` on a dedicated engine without a pool | `error`, and `pools` with `size`, `checked_out`, and `overflow` of the `request` and `background` pools |
| `alembic` | The database revision equals the newest migration of the app | `error`, `expected_head`, `current_revision` |
| `cache` | The metadata cache counters are readable | `error`, and `metadata` with `sum_hits`, `sum_misses`, `hit_rate`, `cache_count`, and `per_cache` |

The details route also returns `version` and `message`. The container health check calls the public route.

| ID | Requirement |
|---|---|
| REQ-API-100 | A failed section must set its `ok` flag to false. It must not change the HTTP status 200 or the `status` value `ok`. |
| REQ-API-101 | Each health database query must stop after 2 seconds. |
| REQ-API-102 | The health checks must not take a connection from the request pool or the background pool. They only read the counters. The sign-in check of `/api/v1/health/details` can use the request pool. |
| REQ-API-103 | The `alembic` section must be false when the database section failed. |
| REQ-API-104 | The public route must return no version, no error text, and no pool data. |
| REQ-API-105 | Error values must be fixed text. They must not contain exception text. |
| REQ-API-151 | The public route must share one result for 5 seconds in each process. Requests at the same time must wait for one check. The details route always runs a new check. |

### Features

| Field | Source |
|---|---|
| `encodes` | `[encode] enabled` |
| `requests` | `[requests] enabled` |
| `subtitles` | `[subtitles] enabled` |
| `notifications` | `[notifications.native] enabled` |
| `watchlists` | `[watchlists] enabled` |
| `custom_lists` | `[watchlists] custom_lists_enabled` |
| `watch_next` | `[watchlists] watch_next_enabled` |
| `watch_next_include_specials` | `[watchlists.native] watch_next_include_specials` |
| `upcoming` | `[watchlists] upcoming_enabled` |
| `upcoming_default_past_days` | `[watchlists.native] upcoming_default_past_days` |
| `upcoming_default_future_days` | `[watchlists.native] upcoming_default_future_days` |
| `continue_watching` | `[playback] continue_watching` |
| `streaming` | `[streams] enabled` |
| `downloads` | `[streams] downloads` |

| ID | Requirement |
|---|---|
| REQ-API-110 | The features route must return the effective configuration values at request time. |
| REQ-API-111 | The features route must return only the flags and the two day counts in the table. |

The flags are hints for the web app. The feature dependencies on the routes enforce the state.

### Dashboard summary

| Field | Meaning |
|---|---|
| `shows`, `movies` | Rows in the library. |
| `torrents` | Torrents with a status other than `finished`. |
| `requests_pending` | Number of pending requests. A superuser gets the count of all users. Other users get their own count. 0 when requests are off. |
| `imports_failed` | Movie and episode files with the state `failed_io` or `failed_no_match`. |
| `imports_ambiguous` | Movie and episode files with the state `ambiguous`. |

| ID | Requirement |
|---|---|
| REQ-API-120 | The summary must need an active and verified user. |
| REQ-API-121 | The summary must count in SQL. It must not load rows or read the disk. |

`web/src/components/providers/user-provider.tsx` asks for the summary after sign-in and keeps it for 30 seconds.

### Static images

The route serves files from `[misc] image_directory`. The optional `w` is a width from 64 to 1200. The route maps it to the nearest of 200, 300, 400, 600, and 800. It stores the variant in the `.variants` folder next to the images.

| ID | Requirement |
|---|---|
| REQ-API-130 | A path that resolves outside the image folder must give HTTP 404. |
| REQ-API-131 | A `w` outside 64 to 1200 must give HTTP 422. |
| REQ-API-132 | A request with `w` must create a variant when none exists or when the source is newer. |
| REQ-API-133 | Simultaneous requests in one process for the same file and the same mapped width must share one successful resize. After a failed resize, each waiting request tries again. The resize must run in a worker thread. |
| REQ-API-152 | The resize must write a temporary file and then replace the variant, so that no request reads a partial file. |
| REQ-API-134 | The route must serve the source file when the resize fails. |
| REQ-API-135 | The route must set the media type from the suffix, with `image/jpeg` as the default. |

[Metadata](domains/metadata.md) describes the poster download and the cleanup of variants.

## OpenAPI schema and generated client

FastAPI builds the schema from the routes. `make openapi` runs two steps:

1. `make openapi-json` imports the app and writes `web/public/openapi.json`. It does not start a server.
2. `pnpm run openapi:orval` generates the TypeScript client in `web/src/lib/api/gen/` from that file.

`web/orval.config.ts` sets one file per API tag, fetch functions, and one mutator, `apiFetch` in `web/src/lib/api/fetch.ts`. The function name comes from the Python handler name. The name `list_watchlists` becomes `listWatchlists`. A new handler name therefore changes the client.

`apiFetch` sends cookies, returns the success body, and throws `ApiError` with `status`, `detail`, and `body` for other answers. It reports HTTP 401 to the sign-in logic. See [frontend](frontend.md).

`ResponseModel` in `miramedia/core/schemas.py` marks fields with defaults as required in the response schema. The generated types then have no optional mark for these fields.

| ID | Requirement |
|---|---|
| REQ-API-140 | A change of a request or response shape must include the output of `make openapi` in the same change. |
| REQ-API-141 | Do not edit `web/public/openapi.json` or `web/src/lib/api/gen/` by hand. |
| REQ-API-142 | CI must fail a pull request with stale API files when it changes `miramedia/`, `pyproject.toml`, `uv.lock`, `web/src/lib/api/`, `web/public/openapi.json`, `web/package.json`, or `web/orval.config.ts`. A pull request that changes none of these paths skips the check. |
| REQ-API-143 | A push to `main` with stale API files must open or update a pull request from the branch `chore/openapi-sync`. |
| REQ-API-144 | The schema version must equal the app version in `pyproject.toml`. |

The jobs are `types-drift` and `openapi-sync` in `.github/workflows/ci.yml`. `make check-ci` has the same drift check.

### API reference page

`/docs/api-reference` shows the schema with Scalar. The page is `web/src/app/(docs)/docs/api-reference/page.tsx`. A self-hosted install reads `/openapi.json` from its own backend. The public docs site sets `NEXT_PUBLIC_OPENAPI_URL` and reads the committed file. The bundle is part of the static export and uses no CDN.

## Versioning and compatibility

`/api/v1` is the only API version. The app version is a separate value. The repository records no deprecation period and no promise to outside clients.

| ID | Requirement |
|---|---|
| REQ-API-150 | The container image must contain the static export and the backend of the same build. |

## Tests

| Topic | Files |
|---|---|
| Core route access and health body | `tests/test_core_router_auth.py`, `tests/test_health_db_timeout.py` |
| Image path safety and variants | `tests/test_proxy_trust_and_image_containment.py`, `tests/test_poster_variant_lock.py`, `tests/test_poster_variant_offload.py` |
| Error text | `tests/test_api_error_sanitization.py`, `tests/test_metadata_error_redaction.py` |
| Token scopes and credentials | `tests/test_api_token_scopes.py`, `tests/test_auth_contract.py` |
| Pagination | `tests/test_pagination.py`, `tests/test_library_list_limits.py`, `tests/test_requests_pagination.py`, `tests/test_encode_pagination.py`, `tests/test_integrity_pagination_sql.py` |
| Rate limits | `tests/test_rate_limit.py` |
| Session release | `tests/test_database_session_release.py`, `tests/test_recommended_session_release.py`, `tests/test_streams_hls_session_release.py` |
| 404 rules and frontend fallback | `tests/test_spa_fallback_assets.py`, `tests/test_arr_shim_paths.py` |
| Headers and CORS | `tests/test_security_headers.py` |
| Schema build and version | `tests/test_smoke.py`, `tests/test_version.py` |
| Client fetch rules | `web/src/lib/api/fetch.test.ts`, `web/src/lib/api/error-detail.test.ts` |

No test in these files covers the lost detail of an `HTTPException` with status 404.

## Known gaps

Conflicts between the docs and the code:

- `web/content/docs/configuration/authentication.mdx` says that six scopes give access to wide areas. Only 20 handlers declare one of these scopes. No route uses `playback:write` or `settings:write`.
- `web/content/docs/advanced-features/performance.mdx` tells the reader to run `pnpm openapi` against a running server. `web/package.json` has no script with this name. The command is `make openapi`, and it needs no server.
- `web/content/docs/api-reference.mdx` says that the schema of an install includes routes that depend on the configuration. `miramedia/main.py` mounts all routers without a condition, so the configuration does not change the paths.

Defects:

- `miramedia/main.py` (`not_found_handler`) replaces the detail of each `HTTPException` with status 404 on API paths with plain text. Routes in several domains still raise it with a detail, and the client never sees the detail.
- `web/src/components/media-picture.tsx` asks for a `.jpeg` file as the fallback image. `miramedia/metadata/utils.py` writes `.jpg`. A browser without AVIF and WebP support gets a 404.
- `miramedia/main.py` exposes only `X-Total-Count` through CORS. Browser code from another origin cannot read `X-Next-Cursor`.
- `miramedia/movies/router.py` and `miramedia/shows/router.py` search with a query without a session release first. `GET /api/v1/movies/lookup/{imdb_id}` also calls the metadata provider without a release.
- `miramedia/media_service.py` (`_bridge_native_added_status`) calls the metadata provider after a database read without a release. The search routes and the recommended routes use it.
- `miramedia/torrents/service.py` (`get_torrent_status`, `cancel_download`, `pause_download`, `resume_download`, `user_pause_download`, `user_resume_download`) calls the torrent client without a release. The routes for one torrent use these methods after a database read.
- `miramedia/torrents/router.py` (`search_torrents_stream`) does not release the session. `miramedia/indexers/service.py` (`_release_before_fanout`) also skips the release for a stream. The request keeps its connection and transaction during the full search.
- `miramedia/indexers/router.py` (`test_indexer_site_stream`) releases the request session, but keeps a background session open while it tests the site.
- `miramedia/logs/router.py` (`export_logs`) reads rows from the database during the response, so a slow client holds a connection until the export ends.
- Both bearer schemes have the same name in the schema. The schema shows only the token URL `users/me/tokens` and not the JWT login route.

Limits:

- `/api/v1/health` reports HTTP 200 also when the database is down. A probe must read the `ok` flags to see this state.
- The response shapes of lists differ. Notifications have no pagination.
- `POST /api/v1/movies` answers 201 when it queues work. `POST /api/v1/shows` answers 202 also when the show exists.
- `HTTPException` in some services ties them to the web layer, for example in `miramedia/encode/preview_service.py`.
- The OpenAPI file declares the image, file, and event stream answers as JSON.

Not verified:

- The target of the trailing slash redirect when `BASE_PATH` is set.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-API-01 | Declare token scopes on the routes that the scope names promise: shows, movie details and changes, watchlists, requests, notifications, playback, settings, indexers, health details, logs, and updates. Token management, streams, and user administration stay limited to sessions. Until then, correct the docs. Open decisions: a scope for stream reads after a security review, and a separate scope for indexer search. | Planned | Design 388 (local plan). The scope check and 20 marks exist. |
| FUT-API-02 | Add a small command-line client for health, search, download, and scan. It reads the token from a file descriptor, an environment variable, or the system keychain. | Candidate | Design 388 (local plan) |
| FUT-API-03 | Require a login for `/openapi.json` on an install. Keep the committed copy public on the docs site. | Candidate | Plan 481 (local plan) |
| FUT-API-04 | Accept a personal API token in the `X-Api-Key` header of the shim, only with `library:read`. The shim stays read-only. Add another client only after a compatibility test with a real client. | Candidate | Design 568 (local plan) |
| FUT-API-05 | Add search, sort, and state filters to `/api/v1/torrents` with a matching total. The browser now loads the full list to search. | Candidate | Plan 282 (local plan) |
| FUT-API-06 | Remove the full torrent list for requests without `limit`. All callers must page first. | Candidate | Code comment in `miramedia/torrents/router.py` |
| FUT-API-07 | Move HTTP errors out of services and raise domain errors. | Candidate | Plans 415 and 552 (local plans) |
| FUT-API-08 | Add a private calendar feed for upcoming titles. A separate secret opens only that route. The user can rotate and revoke it. The route has a rate limit, an `ETag`, and no secret in logs. Open decision: the place of the controls in the web app. | Candidate | Design 320 (local plan). See [watchlists](domains/watchlists.md). |
| FUT-API-09 | Return a JSON `detail` for each 404 on an API path. | Proposal | Known gaps |

Open questions:

- Is `/api/v1` a stable contract for scripts, or only for the web app of the same version?
- Must new lists use the array with a header or the object with `items`?
