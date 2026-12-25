# Security

This document states the security rules that apply to all of MiraMedia.
It also lists known gaps.
Each domain spec owns the detail of its own controls. This document links to the owner.

| Item | Value |
|---|---|
| Version | 1.2.0 |
| Owned files | `miramedia/core/security_headers.py`, `miramedia/filesystem_checks.py`, `miramedia/rate_limit.py`, `miramedia/xml_safety.py` |
| Requirement IDs | `REQ-SEC-NNN` |
| Future IDs | `FUT-SEC-NN` |

## Purpose

MiraMedia is a self-hosted app. One operator runs it for a small group of users.
The app reads content from sites that nobody in that group controls.
It writes to the media library, starts processes, and holds credentials for other services.

The security controls have four goals:

- Stop a client without an account from reading or changing private data.
- Stop a normal user from changing the library or the settings.
- Stop downloaded content from writing outside its directory or running code.
- Reduce the exposure of stored credentials in API responses and logs.

## Scope and ownership

| Owned file | Role |
|---|---|
| `miramedia/core/security_headers.py` | Adds the browser security headers and the Content Security Policy (CSP) |
| `miramedia/rate_limit.py` | Provides the in-process sliding window limiter |
| `miramedia/xml_safety.py` | Parses XML and rejects entity declarations |
| `miramedia/filesystem_checks.py` | Creates the main media, download, and image directories at startup and tests writes in most of them |

`miramedia/filesystem_checks.py` does not limit paths to a directory.
The shared path limits are in `miramedia/media_paths.py` and `miramedia/torrents/paths.py`.

| Topic | Owner spec |
|---|---|
| Login, accounts, API tokens, OpenID Connect | [Auth](domains/auth.md) |
| Archive import, scan, and queue rules | [Imports](domains/imports.md) |
| Torrent payload fetch and screening | [Downloads](domains/downloads.md) |
| Native sites, mirrors, Cloudflare bypass | [Indexers](domains/indexers.md) |
| Release feeds and feed URL redaction | [Feeds](domains/feeds.md) |
| Subtitle plugins, decoder, and Bazarr shim | [Subtitles](domains/subtitles.md) |
| Media server connections | [Viewing sync](domains/viewing-sync.md) |
| Notification providers and webhook client | [Notifications and events](domains/notifications-and-events.md) |
| File streams and playback progress | [Streaming and playback](domains/streaming-and-playback.md) |
| Settings, logs, and diagnostics | [System](domains/system.md) |
| Endpoint list and access column | [API](api.md) |
| Configuration keys | [Configuration](configuration.md) |
| CI, release, and test gates | [Quality and release](quality-and-release.md) |

## Trust model

### Assets

| Asset | Location | Main risk |
|---|---|---|
| Media library | Directories under `[misc]` in the configuration | Deletion, or an overwrite outside the library |
| Service credentials | `config.toml` and the stored settings overrides | Disclosure to a user, a log, or a wrong host |
| Token secret | `[auth] token_secret` | Forged sessions |
| Password hashes and API token hashes | PostgreSQL, see [Data model](data-model.md) | Offline guesses |
| Watch history and requests | PostgreSQL | Disclosure to another user |
| Host CPU, disk, and memory | The container and its volumes | Exhaustion through large or hostile input |
| Internal network | The network that the container can reach | Requests that an attacker chooses |

### Actors

| Actor | Trust | Controls |
|---|---|---|
| Anonymous client | None | Access dependencies, rate limits, security headers |
| Signed-in user | Can read the full library. Can change own watchlists, requests, and playback progress. | `current_active_user` in `miramedia/auth/users.py` |
| Superuser | Full control of the app, its settings, and its files | `current_superuser` in `miramedia/auth/users.py` |
| API token holder | The rights of the token owner, limited by the token scopes | `miramedia/auth/token_scopes.py` |
| Bazarr | Can read library data through the shim with one shared key | `miramedia/subtitles/arr_shim/auth.py` |
| External service | Trusted for its function, not for its content | The limits and validation in the requirements below |
| Untrusted content | None | Screening, archive limits, path checks, parsers with limits |

External services are indexer sites, metadata providers, subtitle providers, download clients, identity providers, Jellyfin, Seerr, Bazarr, and notification services.
Untrusted content is torrent payloads, archives, subtitle files, feed XML, poster images, and indexer HTML.

### Trust boundaries

```mermaid
flowchart LR
    anon[Anonymous client] -->|public routes| proxy[Reverse proxy]
    user[Signed-in user] -->|cookie| proxy
    admin[Superuser] -->|cookie| proxy
    token[API token holder] -->|bearer token| proxy
    proxy -->|forwarded headers| app[MiraMedia]
    app --> db[(PostgreSQL)]
    app --> lib[(Media library)]
    app --> clients[Download clients]
    app --> media[Media servers and request servers]
    sites[Indexer sites and feeds] -->|HTML, XML, JSON| app
    providers[Metadata and subtitle providers] -->|JSON, images, archives| app
    idp[Identity provider] -->|signed ID token| app
    clients -->|downloaded files| lib
```

The reverse proxy is optional. The compose file publishes the app directly on port 8000 (`docker-compose.yaml`).

## Authentication and authorization

### Access rules

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-001 | Every route that returns or changes private data must have an access dependency on its router or on the route. | `miramedia/main.py`, `miramedia/auth/users.py` |
| REQ-SEC-002 | An access dependency must answer 401 when the request has no valid credential, or when the user record from that credential is not active. | `_current_user_dependency` in `miramedia/auth/users.py` |
| REQ-SEC-003 | An access dependency must answer 403 when the account is not verified, except for dependencies that allow unverified accounts by name. | `miramedia/auth/users.py` |
| REQ-SEC-004 | A superuser route must answer 403 when the authenticated user record is active and is not a superuser. While `requests.enabled` is false, the request routes answer 503 before this check. | `current_superuser` in `miramedia/auth/users.py`, `miramedia/requests/dependencies.py` |
| REQ-SEC-005 | A route must refuse an API token unless the route declares a token scope and the token holds that scope. | `miramedia/auth/token_scopes.py` |
| REQ-SEC-006 | API token creation and revocation must need an interactive session. An API token cannot create or revoke a token. | `current_interactive_user` in `miramedia/auth/users.py`, `miramedia/auth/router.py` |
| REQ-SEC-007 | The settings, logs, indexers, diagnostics, encode, and prune routers must need a superuser for every route. | `miramedia/settings/router.py`, `miramedia/logs/router.py`, `miramedia/indexers/router.py`, `miramedia/diagnostics/router.py`, `miramedia/encode/router.py`, `miramedia/prune/router.py` |
| REQ-SEC-008 | The routes that delete media files, control downloads, or change imports must need a superuser. | `miramedia/shows/router.py`, `miramedia/movies/router.py`, `miramedia/torrents/router.py`, `miramedia/imports/router.py` |
| REQ-SEC-009 | While requests are enabled, a regular user gets 403 from the direct add routes. | `require_can_add_media` in `miramedia/auth/users.py` |
| REQ-SEC-010 | The Bazarr shim must compare its key in constant time and must answer 401 when no shim key is configured. | `miramedia/subtitles/arr_shim/auth.py` |
| REQ-SEC-011 | The metrics endpoint `/api/v1/metrics` must need a superuser unless `[misc] metrics_public` is true. | `miramedia/main.py` |
| REQ-SEC-130 | The API schema at `/openapi.json` must need a login. | `openapi_schema` in `miramedia/main.py` |
| REQ-SEC-126 | The library routes for ordinary users must return only the names of the libraries. The import list must need a superuser, because its rows contain folder paths of the server. | `miramedia/shows/router.py`, `miramedia/movies/router.py`, `miramedia/imports/router.py` |

FastAPI does not add an access dependency by itself.
A new router without a dependency is public.
`tests/test_route_access.py` reads all routes and compares the routes without an access dependency with a reviewed list.
API tokens do have default deny in code. A route without a scope declaration refuses every token.

### Public routes

These routes accept a request without a credential.

| Route | Reason | Source |
|---|---|---|
| `/api/v1/health` | Container health check | `miramedia/core/router.py` |
| `/api/v1/features` | Feature flags for the app shell | `miramedia/core/router.py` |
| `/api/v1/static/image/{filename}` | Posters | `miramedia/core/router.py` |
| `/api/v1/auth/metadata` | Login page options | `miramedia/auth/router.py` |
| Login, registration, password reset, email verification | They create or recover a session | `miramedia/main.py`, `miramedia/auth/account_routes.py` |
| First administrator setup | It creates the administrator while no account exists | `get_setup_router` in `miramedia/auth/account_routes.py` |
| OpenID Connect authorize and callback | They create a session | `miramedia/auth/oauth_router.py` |
| `POST /api/v1/analytics/vitals` | Browser performance reports, hidden from the schema | `miramedia/observability/router.py` |
| `GET /api/v1/analytics/budgets` | Fixed performance limits, hidden from the schema | `miramedia/observability/router.py` |
| `/api/v1/analytics/csp` | Reports of blocked browser resources | `miramedia/observability/router.py` |
| Static app files | The app shell and the documentation pages | `miramedia/main.py` |

### Ownership checks

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-012 | In an API request to the watchlist routes, every watchlist read and write must be limited to the lists of the caller. Library prune is not limited in this way. It reads the watchlist items of all users to find protected titles. | `miramedia/watchlists/repository.py`, `miramedia/prune/repository.py` |
| REQ-SEC-013 | In an API request, playback progress and `media_watch_state` queries must filter by the user ID of the caller. Background jobs such as prune and viewing sync can read the rows of many users. | `miramedia/playback/repository.py`, `miramedia/watchlists/repository.py`, `miramedia/prune/repository.py`, `miramedia/viewing_sync/proposal.py` |
| REQ-SEC-014 | A token revocation must answer 404 when the token belongs to another user. | `miramedia/auth/router.py` |
| REQ-SEC-015 | A read, an update, or a delete of one request must answer 404 when the caller is not the owner and is not a superuser. While `requests.enabled` is false, the routes answer 503 before this check. | `_authorize_owner` in `miramedia/requests/router.py`, `miramedia/requests/dependencies.py` |
| REQ-SEC-016 | The request approval and rejection routes must need a superuser. The app approves a new request without this step when the caller is a superuser or when `[requests] auto_approve_users` is true. That key is false by default. | `miramedia/requests/router.py`, `miramedia/requests/service.py`, `miramedia/requests/config.py` |

A 404 answer hides whether the ID exists.

### Shared data by design

Every verified user can see these records. They have no owner:

- Shows, movies, seasons, episodes, and their files. The user can stream or download each file (`miramedia/streams/router.py`).
- Torrents and import status (`miramedia/torrents/router.py`, `miramedia/imports/router.py`).

### Sessions and passwords

[Auth](domains/auth.md) owns the detail. The rules with effect on other domains are below.

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-017 | The app must refuse to start with a placeholder token secret or a token secret shorter than 32 characters, unless `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET` is `1`. | `miramedia/auth/config.py` |
| REQ-SEC-018 | The app must store passwords as Argon2id hashes and must upgrade an old bcrypt hash at the next login. | `miramedia/auth/passwords.py` |
| REQ-SEC-019 | Login must do a hash operation for an unknown account, so that response time does not show whether the account exists. | `miramedia/auth/users.py` |
| REQ-SEC-020 | A password change or reset must store the time of the change together with the password and must delete all API tokens of the user. The session check must refuse a session that was issued before the second of the time in the user record that it reads. | `miramedia/auth/users.py` |
| REQ-SEC-021 | The OpenID Connect login must use PKCE, a nonce, a signed state value, and a state cookie. | `miramedia/auth/oauth_router.py`, `miramedia/auth/oauth_state.py` |
| REQ-SEC-022 | The OpenID Connect client must accept only asymmetric signature algorithms and must check issuer, audience, expiry, and nonce. | `miramedia/auth/oidc_client.py` |
| REQ-SEC-023 | The OpenID Connect login must not link an identity to an existing local account by email address. | `miramedia/auth/oauth_router.py`, `miramedia/auth/oauth_identity.py` |
| REQ-SEC-115 | The app must have no default login. While no account exists, only the setup route and a provider login of a member of `admin_groups` can create an account. | `miramedia/auth/users.py`, `miramedia/auth/oauth_router.py` |

## Path safety

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-024 | A path from an import request or from the import cache must resolve to a location inside a configured library root before the app reads it. A path in a torrent file mapping must resolve inside the directory of that torrent. | `resolve_path_within_roots` in `miramedia/media_paths.py`, `miramedia/imports/scan_resolve.py`, `miramedia/imports/service.py`, `map_torrent_files` in `miramedia/torrents/route_orchestration.py` |
| REQ-SEC-025 | An import worker must repeat the path check, because the path can change after the request. | `miramedia/imports/service.py` |
| REQ-SEC-026 | A stream must bind the requested `file_id` to its movie or episode and must keep the resolved file inside a configured media root. | `miramedia/streams/router.py` |
| REQ-SEC-027 | An HLS segment name must resolve inside the segment directory of its video. | `resolve_within` in `miramedia/torrents/paths.py`, `miramedia/streams/router.py` |
| REQ-SEC-028 | The image route must resolve the file name and must refuse a path outside the image directory. | `serve_image` in `miramedia/core/router.py` |
| REQ-SEC-029 | The static app handler must serve only files from the directory in `FRONTEND_FILES_DIR`. The compressed `.br` and `.gz` copies must pass the same path check as the plain file. With `FRONTEND_FOLLOW_SYMLINKS` set to `true`, a symbolic link in the directory can point to another place. | `CachedStaticFiles` in `miramedia/main.py` |
| REQ-SEC-030 | When the app builds a directory path or a job name from a torrent or Usenet title, the name must be one path component without separators, control characters, or a reserved device name. The app must refuse a title that is not one safe path component. | `torrent_title_path_component` in `miramedia/torrents/paths.py`, `miramedia/torrents/backends/sabnzbd.py` |
| REQ-SEC-031 | Before the app itself deletes a torrent directory or a stored torrent file, it must refuse a root directory, a symbolic link, a control directory, and any path outside the torrent roots. | `_is_safe_deletion_target` in `miramedia/torrents/paths.py`, `miramedia/torrents/backends/native.py` |
| REQ-SEC-032 | A naming template result must pass through path component cleanup before the app creates a directory or a file. | `sanitize_path_component` in `miramedia/naming.py` |
| REQ-SEC-033 | A library move must accept only the name `Default` or a configured library name and must refuse source and target directories that are equal or nested. | `move_media_library`, `_validate_move_roots` in `miramedia/media_service.py` |
| REQ-SEC-034 | A library move must keep the source directory when a file fails to transfer. | `move_media_library` in `miramedia/media_service.py` |
| REQ-SEC-035 | A subtitle deletion must accept only a bare file name that is in the current candidate list, has a subtitle extension, and is not a symbolic link. | `miramedia/subtitles/service.py` |
| REQ-SEC-036 | An encode job must keep its source file inside the library directory of the title. At the start, the job resolves a symbolic link and refuses a target outside that directory. Recovery and the replacement of the original file must refuse a symbolic link. | `miramedia/encode/worker.py`, `miramedia/encode/service.py`, `miramedia/encode/commit.py` |
| REQ-SEC-037 | The log export must read rows from the database and must not accept a path. One export has a limit of 100,000 rows. | `miramedia/logs/router.py`, `iter_filtered` in `miramedia/logs/repository.py` |

A path outside the roots gives the same 404 answer as a missing scan entry (`miramedia/imports/scan_resolve.py`).
The answer does not show whether the path exists.

## Untrusted content

### Archives

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-038 | The import code must extract only zip, tar, tar.gz, tar.bz2, gzip, and bzip2 archives. | `miramedia/imports/archive_extraction.py`, `miramedia/imports/archive_parsers.py` |
| REQ-SEC-039 | The import code must reject rar, 7z, FreeArc, tar.xz, zip64, encrypted zip, and multi-disk zip archives. | `miramedia/imports/archive_extraction.py`, `miramedia/imports/archive_parsers.py` |
| REQ-SEC-040 | An archive must have at most 10,000 entries. | `MAX_ARCHIVE_ENTRIES` in `miramedia/imports/archive_extraction.py` |
| REQ-SEC-041 | An archive must expand to at most 50 GiB. The app counts bytes while it reads and does not trust the declared size. | `MAX_EXPANDED_BYTES` in `miramedia/imports/archive_extraction.py` |
| REQ-SEC-042 | An archive entry name must not be absolute, contain a `..` path part, contain a backslash or a control character, use a reserved Windows device name, or match another entry after case folding. It must also not contain a wildcard character, a colon, a percent-encoded separator, or a percent-encoded `..`. | `_validate_entry_name` in `miramedia/imports/archive_extraction.py`, `miramedia/imports/archive_parsers.py` |
| REQ-SEC-043 | The import code must accept only regular files and directories from a tar archive, and must reject symbolic links in a zip archive. It writes a zip entry of another special type as a regular file. | `miramedia/imports/archive_parsers.py` |
| REQ-SEC-044 | The import code must extract into a private staging directory and must publish the result only after all entries pass validation. | `miramedia/imports/archive_staging_io.py`, `miramedia/imports/archive_publication.py` |

### Torrents and release screening

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-045 | A torrent file upload must be at most 5 MiB. | `MAX_TORRENT_UPLOAD_BYTES` in `miramedia/torrents/router.py` |
| REQ-SEC-046 | A fetched torrent file must be at most 32 MiB. | `miramedia/torrents/fetch.py` |
| REQ-SEC-047 | The app must reject a torrent with a release title that contains one of these separate words: `exe`, `msi`, `lnk`, `pif`, `vbs`, `vbe`, `jse`, `wsf`, `wsh`, `ps1`, `cmd`, or `apk`. | `EXECUTABLE_TITLE_TOKENS` and `is_malware_release_title` in `miramedia/torrents/parsing.py`, `miramedia/torrents/screening.py`, `miramedia/torrents/service.py` |
| REQ-SEC-048 | The app must reject a torrent whose info hash is on the deny list, before and after the download client adds it. | `miramedia/torrents/screening.py`, `download` in `miramedia/torrents/service.py` |
| REQ-SEC-049 | The app must reject a torrent when the content check of its file list finds no meaningful video file. A video of 50 MiB or more counts. A video named `README` does not count when the torrent also has an executable file of 50 MiB or more. | `miramedia/torrents/inspection.py` |
| REQ-SEC-050 | After the app adds a torrent, the screening step must check the file list that the download client gives. The job that finds finished downloads must check the list again before it stores the finished status. | `miramedia/torrents/screening.py`, `detect_finished_downloads` in `miramedia/scheduler_tasks/media.py` |

The checks stop wrong or hostile downloads early. They are not a malware scanner.
The app does not run downloaded files.

### XML

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-051 | All XML from an indexer or a feed must go through `fromstring` in `miramedia/xml_safety.py`. | `miramedia/feeds/envelope.py`, `miramedia/indexers/backends/torznab_mixin.py`, `miramedia/indexers/backends/jackett.py`, `miramedia/indexers/sites/showrss.py`, `miramedia/indexers/sites/tokyotosho.py` |
| REQ-SEC-052 | The XML parser must reject a document that declares an entity. | `XmlEntitiesForbiddenError` in `miramedia/xml_safety.py` |
| REQ-SEC-053 | The XML parser must refuse to run with an Expat library older than 2.7.2. | `MIN_EXPAT_VERSION` in `miramedia/xml_safety.py` |
| REQ-SEC-054 | The XML parser must not fetch an external document. | `miramedia/xml_safety.py` |

### Subtitles

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-055 | The plugin adapter must limit each response body that a plugin receives to 10 MiB. | `miramedia/subtitles/bounded_decode.py`, `miramedia/subtitles/plugins/adapter.py` |
| REQ-SEC-056 | The subtitle ZIP decoder must refuse an archive with more than 64 entries and a member that expands to more than 5 MiB. | `miramedia/subtitles/bounded_decode.py` |
| REQ-SEC-057 | The subtitle ZIP decoder must refuse a member with a declared compression ratio of more than 100. | `miramedia/subtitles/bounded_decode.py` |
| REQ-SEC-058 | The subtitle decoder must accept only `.srt`, `.sub`, `.ass`, `.ssa`, and `.vtt` members and must refuse encrypted members. | `miramedia/subtitles/bounded_decode.py` |
| REQ-SEC-059 | The plugin adapter must refuse rar and 7z subtitle archives and unsafe member names. | `miramedia/subtitles/plugins/adapter.py` |
| REQ-SEC-060 | The subtitle stream must refuse an SRT file larger than 5 MiB with status 413. | `miramedia/streams/router.py` |

### Images

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-061 | A poster download must be at most 50 MiB. The app counts the bytes while it reads. | `_MAX_POSTER_DOWNLOAD_BYTES` in `miramedia/metadata/utils.py` |
| REQ-SEC-062 | A poster must have at most 64,000,000 pixels before Pillow gives a size warning. Pillow must stop at two times that value. | `_MAX_POSTER_PIXELS` in `miramedia/metadata/utils.py` |
| REQ-SEC-063 | The image route must create resized images only in the fixed widths 200, 300, 400, 600, and 800. | `miramedia/core/router.py` |

REQ-SEC-063 stops a public client from filling the disk with image variants.

## Outbound requests

### URL sources and checks

This table shows the URL sources and their rules.

| URL source | Who sets it | Checks in code | Address rule |
|---|---|---|---|
| Torrent download URL | Indexer site or superuser | HTTP or HTTPS, no user info, 5 redirects at most (`miramedia/torrents/fetch.py`) | Private, shared, loopback, link-local, multicast, and reserved addresses refused. Switches permit private addresses (REQ-SEC-125) |
| Poster URL | Metadata provider | HTTP or HTTPS, 5 redirects at most, 120 seconds in total (`miramedia/metadata/utils.py`) | Private, loopback, and link-local addresses refused |
| Webhook URL | Superuser. No provider uses it yet. | HTTPS, no user info, webhook destination policy (`miramedia/notifications/destination_policy.py`, `miramedia/notifications/webhook_client.py`) | Private addresses need an opt-in |
| Jellyfin URL | Superuser | Same policy as webhooks, with HTTP and private addresses allowed (`miramedia/viewing_sync/jellyfin/client.py`) | Link-local, multicast, and unspecified refused |
| Native mirror URL | Superuser | Bare HTTPS origin without credentials, path, or query, when a person creates a native site or adds a mirror to it (`miramedia/indexers/mirror_state.py`) | The superuser selects the address |
| Indexer, Jackett, Prowlarr, and Torznab URLs | Superuser | Only a superuser can change the value (`miramedia/indexers/router.py`, `miramedia/settings/router.py`) | The superuser selects the address |
| Gotify, ntfy, Bazarr, and Seerr URLs | Superuser | HTTP or HTTPS, integration rule at each request (REQ-SEC-132) | Link-local, multicast, and unspecified refused |
| Mail server, qBittorrent, Transmission, and SABnzbd hosts | Superuser | Integration rule at the connection (REQ-SEC-132) | Link-local, multicast, and unspecified refused |
| OpenID Connect configuration endpoint | Operator or superuser | The issuer must use HTTPS or a loopback address (`miramedia/auth/oauth_identity.py`). An `https` discovery URL needs `https` endpoints (`miramedia/auth/oidc_client.py`). | Link-local, multicast, and unspecified refused for the discovery URL |
| Connection test targets in Settings | Superuser | URL or host syntax, 8 second limit (`miramedia/settings/integration_tests.py`) | Link-local, multicast, and unspecified refused |

### Rules

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-064 | When the app fetches a torrent file or a poster from a URL that an external service gives, it must use HTTP or HTTPS and must check every resolved address before it connects. | `miramedia/torrents/fetch.py`, `miramedia/metadata/utils.py` |
| REQ-SEC-065 | The app must repeat the full URL check for every redirect of a torrent or poster download. | `miramedia/torrents/fetch.py`, `miramedia/metadata/utils.py` |
| REQ-SEC-066 | When the app fetches a torrent file, it must connect to the address that passed the check. Each thread must have its own pin. | `_dns_pin` in `miramedia/torrents/fetch.py` |
| REQ-SEC-067 | The HTML, JSON, and magnet fetches of the native sites and the connection test of a native site must refuse an answer when the final origin is not a configured mirror or its `www.` form. A request to an `https` mirror must not accept an answer over plain HTTP. | `_require_tracker_origin` in `miramedia/indexers/sites/base.py`, `is_allowed_mirror_origin` in `miramedia/indexers/mirrors.py`, `miramedia/indexers/site_test.py` |
| REQ-SEC-068 | The webhook policy must refuse link-local, multicast, and unspecified addresses, also when private addresses are allowed. | `validate_webhook_url` in `miramedia/notifications/destination_policy.py` |
| REQ-SEC-069 | The webhook client must ignore proxy environment variables, connect only to the address that passed the policy, and follow only 307 and 308 redirects on the same origin. It must refuse a request without a matching pin. No product code calls the client yet. | `miramedia/notifications/webhook_client.py` |
| REQ-SEC-116 | With `use_tls`, a mail server connection must check the certificate and the host name before it sends the password, unless `allow_self_signed` is true. | `open_smtp` in `miramedia/notifications/utils.py` |
| REQ-SEC-117 | The shared address rule must treat an IPv6 form of an IPv4 address in the same way as that IPv4 address. The forms are IPv4-mapped, IPv4-compatible, IPv4-translated, NAT64 with the well-known prefix, and 6to4. A site-local address must count as a private address. Webhooks, posters, torrent files, and the Jellyfin client use this rule. | `validate_resolved_address` in `miramedia/notifications/destination_policy.py` |
| REQ-SEC-118 | A poster download must connect only to an address that passed the check, and it must stop after 120 seconds in total. | `miramedia/metadata/utils.py` |
| REQ-SEC-125 | The switch of Prowlarr or Jackett must permit private torrent addresses only for the host and port of that service, and only while the service is on. The switch of the native indexer permits each private address and must be off by default. | `_private_network_allowed` in `miramedia/torrents/fetch.py` |
| REQ-SEC-119 | The Gotify, ntfy, Pushover, Bazarr, and qBittorrent clients must not follow a redirect with a message or a credential. The answer counts as a failure. When the qBittorrent host has no protocol, the client library finds the protocol with a `HEAD` request that has no credential, and only that request can follow a redirect. | `miramedia/notifications/service_providers/`, `miramedia/subtitles/bazarr_client.py`, `miramedia/torrents/backends/qbittorrent.py` |
| REQ-SEC-124 | The qBittorrent client and its connection test must keep the protocol of the configured host. They must not change from `https://` to `http://`. | `miramedia/torrents/backends/qbittorrent.py`, `miramedia/settings/integration_tests.py` |
| REQ-SEC-120 | A provider with an `https` discovery URL must be refused when its authorization, token, user information, or key endpoint does not use `https`. | `miramedia/auth/oidc_client.py` |
| REQ-SEC-121 | The feed poller must refuse a redirect to another host or port and a body above 32 MiB. | `miramedia/feeds/poller.py` |
| REQ-SEC-122 | The providers `subdl`, `subsource`, and `yifysubtitles` must download only over HTTPS on port 443 from the domain of the provider. They must stop at 10 MiB, at 5 redirects, and at 120 seconds in total. | `bounded_get` in `miramedia/subtitles/bounded_decode.py`, `miramedia/subtitles/providers/` |
| REQ-SEC-132 | A connection to an integration that a superuser configures, and its connection test, must use HTTP or HTTPS for a URL. It must be refused when each address of the host is link-local, multicast, or unspecified. Private and loopback addresses are permitted. | `check_integration_target` in `miramedia/notifications/destination_policy.py` |
| REQ-SEC-070 | Only a superuser must be able to start a connection test. | `miramedia/settings/router.py` |
| REQ-SEC-071 | The SABnzbd client must refuse redirects, because each request contains the API key. | `miramedia/torrents/backends/sabnzbd_http.py` |

Many operators run Jellyfin, Jackett, and similar services on a private network.
A rule that refuses all private addresses would break these connections.

## Injection

### SQL

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-072 | A query must use SQLAlchemy expressions or bound parameters for every value. | `miramedia/logs/repository.py`, `miramedia/imports/repository.py` |
| REQ-SEC-073 | Text that the code inserts into a raw SQL statement must come from constants in the code. | `_execute_reconcile_values` in `miramedia/imports/repository.py`, `miramedia/playback/repository.py`, `miramedia/diagnostics/database.py` |

The import repository inserts a generated `VALUES` clause into a statement.
The clause contains parameter names only. The values stay bound parameters.

### Processes

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-074 | The app must start a process with an argument list and without a shell. | `miramedia/torrents/mediainfo.py`, `miramedia/streams/transcode.py`, `miramedia/encode/backends/native.py`, `miramedia/cloudflare/bypass.py` |
| REQ-SEC-075 | The media probe, the HLS encode, and the library encode must pass a file name with a `file:` prefix, so that the FFmpeg tools do not read the name as a network protocol. The embedded subtitles provider must pass an absolute path. | `_run_ffprobe` in `miramedia/torrents/mediainfo.py`, `miramedia/streams/transcode.py`, `miramedia/encode/ffmpeg.py`, `miramedia/subtitles/plugins/adapter.py` |
| REQ-SEC-076 | A media probe must have a time limit. | `miramedia/torrents/mediainfo.py` |
| REQ-SEC-077 | Encode values that reach ffmpeg must pass range or allowlist checks. | `miramedia/encode/ffmpeg.py`, `miramedia/encode/config.py` |

### Templates and headers

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-078 | Notification email HTML must escape the message text, and the subject must not contain a line break from a title. | `miramedia/notifications/service_providers/email.py` |
| REQ-SEC-079 | Only a superuser must be able to set a naming template. | `miramedia/naming.py`, `miramedia/settings/router.py` |
| REQ-SEC-080 | A subtitle language in a stream route must match a language code pattern and must not contain a path separator. | `miramedia/streams/router.py` |

A naming template uses Python format syntax. A template with an unknown field falls back to the default template.
The app does not use a server-side HTML template engine.

## Browser controls

### Response headers

`miramedia/main.py` adds `SecurityHeadersMiddleware`.
It adds these headers to each response that passes through it.
The 500 answer to an unhandled error does not pass through it. `unhandled_error_handler` adds the same headers to that answer.

| Header | Value |
|---|---|
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `same-origin` |
| `Permissions-Policy` | Camera, microphone, and geolocation disabled |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Strict-Transport-Security` | `max-age` of 31536000 seconds with subdomains, only when session cookies are secure |

The CSP has these directives.

| Directive | Allowed sources |
|---|---|
| `default-src` | `'self'` |
| `script-src` | `'self'`, and the SHA-256 hash of each inline script of the page |
| `style-src` | `'self'`, `'unsafe-inline'` |
| `img-src` | `'self'`, `data:`, `blob:`, `https:` (posters in search results) |
| `media-src` | `'self'`, `blob:` |
| `worker-src` | `'self'`, `blob:` |
| `form-action` | `'self'` |
| `connect-src` | `'self'` |
| `frame-ancestors` | `'none'` |
| `object-src` | `'none'` |
| `base-uri` | `'self'` |
| `report-uri` | `/api/v1/analytics/csp` |

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-081 | Every HTTP response that passes through the middleware, and the 500 answer to an unhandled error, must have the first five headers in the table above. | `miramedia/core/security_headers.py`, `unhandled_error_handler` in `miramedia/main.py` |
| REQ-SEC-082 | The app must send HSTS only when session cookies use the secure flag. | `miramedia/core/security_headers.py` |
| REQ-SEC-083 | The app must send the CSP when `[misc] csp_enabled` is true, and must send it in enforcement mode when `[misc] csp_enforce` is also true. Both are true by default. | `miramedia/core/security_headers.py`, `miramedia/config.py` |
| REQ-SEC-128 | The policy of a page must have the hash of each inline script of that page, and must not permit other inline scripts. A 304 answer must have no policy, because it would replace the stored one. | `page_headers` in `miramedia/core/security_headers.py`, `miramedia/main.py` |
| REQ-SEC-129 | The report route must accept at most 16 KiB, must log only the directive and the origin, and must log each pair one time a day, with a maximum of 100 pairs. | `miramedia/observability/router.py` |

### Cookies and cross-site requests

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-084 | The session cookie must be HTTP-only and must use `SameSite=lax`. | `miramedia/auth/transports.py` |
| REQ-SEC-085 | The session cookie must use the secure flag when `[auth] cookie_secure` is true, or when that key is not set and `[misc] frontend_url` uses HTTPS. | `miramedia/auth/transports.py`, `miramedia/auth/users.py` |
| REQ-SEC-086 | The API must allow cross-origin requests with credentials only from `[misc] cors_urls`. The default list is empty. | `miramedia/main.py`, `miramedia/config.py` |

The `SameSite=lax` rule is the control against cross-site writes.
A browser does not send a `SameSite=lax` cookie with a cross-site `POST`, `PUT`, `PATCH`, or `DELETE` request.
The OpenID Connect login has its own state cookie (`miramedia/auth/oauth_state.py`).

`MIRAMEDIA_CORS_URLS` is a variable for the development compose file only.
`docker-compose.dev.yaml` copies it to `MIRAMEDIA_MISC__CORS_URLS`, and the app reads that value as `[misc] cors_urls`.

### Script injection in the web app

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-087 | The web app must show external text through React text nodes. It must not use `dangerouslySetInnerHTML` or `innerHTML`. | `web/src/` |
| REQ-SEC-088 | The web app must not store a session token or an API token in browser storage. | `web/src/lib/api/fetch.ts`, `web/src/components/nav/version-update.tsx` |

The API client sends the session cookie with `credentials: "include"` (`web/src/lib/api/fetch.ts`).
Browser storage holds only interface preferences, for example collapsed groups (`web/src/components/data-list/data-list-group.tsx`).

The documentation pages are MDX files from the repository (`web/content/docs/`).
MDX can run code, but only at build time and only from reviewed files. Users cannot add MDX content.

## Rate limits and proxy trust

### Limits

| Action | Limit | Key | Source |
|---|---|---|---|
| Password login | 10 in 60 seconds | Client address, and account name | `miramedia/main.py` |
| First administrator setup | 10 in 60 seconds | Client address | `miramedia/main.py` |
| Forgot password and reset password | 5 in 300 seconds for each path | Client address, and email for forgot password only | `miramedia/main.py` |
| Registration | 5 in 3,600 seconds | Client address, and email | `miramedia/main.py` |
| Verification and verification request | 5 in 900 seconds for each path | Client address, and email for the request only | `miramedia/main.py` |
| Connection tests in Settings | 5 in 60 seconds | Superuser | `miramedia/settings/router.py` |
| Failed Bazarr shim keys | 30 in 60 seconds | Client address | `miramedia/subtitles/arr_shim/auth.py` |
| Web vitals intake | 60 in one minute by default | Client address | `miramedia/observability/router.py` |

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-089 | A request over the limit must get status 429 with a `Retry-After` header of at least 1 second. Exception: the 429 answer of the web vitals intake has no `Retry-After` header. | `SlidingWindowLimiter` in `miramedia/rate_limit.py`, `miramedia/observability/router.py` |
| REQ-SEC-090 | The login limits must count each client address and each account name separately. | `miramedia/main.py` |
| REQ-SEC-091 | An auth limit and the limit for failed Bazarr shim keys must be divided by the number of web workers, with a minimum of 1 request. | `effective_budget` in `miramedia/rate_limit.py`, `miramedia/subtitles/arr_shim/auth.py` |
| REQ-SEC-092 | One limiter must hold at most 10,000 keys and must evict the least recently used key that is not at its limit first. | `_MAX_KEYS` in `miramedia/rate_limit.py` |

The web vitals intake has its own limiter. Its 429 answer has no `Retry-After` header (`miramedia/observability/router.py`).

The limiter stores its counts in process memory.

### Forwarded headers

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-093 | The app must read a forwarded client address only from a peer in `[misc] trusted_proxy_hosts`. The default list has only the local host. The example file adds the private networks for containers. In the container, the web server must run with `--no-proxy-headers`, so that `FORWARDED_ALLOW_IPS` has no effect. | `miramedia/main.py`, `miramedia/config.py`, `scripts/startup.sh` |

The default trusted list is `127.0.0.1`, `::1`, `10.0.0.0/8`, `172.16.0.0/12`, and `192.168.0.0/16`.
The value `*` trusts every peer. An operator must use it only when the app port is not reachable by clients.

## Secrets

### Locations

| Secret | Location | Form |
|---|---|---|
| Database password | `[database] password` | Stored value |
| Token secret | `[auth] token_secret` | Stored value |
| Service passwords and API keys | `config.toml` or the stored settings overrides | Stored value |
| Native and Torznab indexer keys | PostgreSQL, see [Indexers](domains/indexers.md) | Stored value |
| User passwords | PostgreSQL | Argon2id hash |
| API tokens | PostgreSQL | SHA-256 hash and the last 4 characters |
| Identity provider tokens | `oauth_account` table | Stored value |

An operator must protect a database backup and a copy of `config.toml` as secret data.

### Rules

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-094 | The settings API must replace the stored value of each field in `CREDENTIAL_FIELD_NAMES` and `EXTRA_SECRET_OVERRIDE_PATHS` with the mask `********`. The Cloudflare `proxy` value is masked only when the address contains a credential. | `mask_secret_values` in `miramedia/settings/validation.py` |
| REQ-SEC-095 | The settings API must not return `auth.token_secret` or the `[database]` section. | `REDACTED_FIELDS` in `miramedia/settings/service.py`, `SETTINGS_SECTIONS` in `miramedia/settings/composition.py` |
| REQ-SEC-096 | A settings write that contains the mask must keep the stored credential. In a list, the app restores the credential by index and drops it when the stored overrides have none at that index. | `strip_masked_values` in `miramedia/settings/validation.py` |
| REQ-SEC-097 | A connection test must refuse a masked credential when a field in `CONNECTION_IDENTITY_FIELDS` changes, or when the request turns off a transport check that the stored settings do not turn off. | `masked_credential_with_changed_target` in `miramedia/settings/validation.py`, `miramedia/settings/router.py` |
| REQ-SEC-098 | The Settings page must show a masked credential as an empty field and must not offer to reveal it. Exception: the Cloudflare API token field and the Firecrawl API key field show the mask itself as hidden characters. See gap 4 in "Known gaps". | `resolveSecretInputState` in `web/src/lib/secret-mask.ts`, `web/src/components/ui/secret-input.tsx`, `web/src/app/(dashboard)/dashboard/system/settings/tabs/general-tab.tsx` |
| REQ-SEC-099 | An API token must appear in clear text only in the response that creates it. | `miramedia/auth/api_tokens.py`, `miramedia/auth/router.py` |
| REQ-SEC-123 | An HLS segment, a playlist of a running encode, and a subtitle answer must carry `no-store`. | `miramedia/streams/router.py` |
| REQ-SEC-100 | Before the app stores or logs the download URL of a feed item, it must reduce the URL to the scheme, the host, and a fingerprint. A GUID that is a URL must become a fingerprint. | `miramedia/feeds/redact.py`, `miramedia/feeds/service.py` |
| REQ-SEC-101 | The torrent fetch code must log only the scheme, the host, the port, and the type of an error. An error that it raises must not contain the URL. | `_redact_torrent_url` in `miramedia/torrents/fetch.py` |
| REQ-SEC-131 | Each log output must apply one redaction rule to the finished entry, including the traceback. It must remove the user information, the query, and long keys of a URL, magnet links, values of credential names, bearer tokens, and email addresses. | `redact_log_text` in `miramedia/logging.py` |
| REQ-SEC-102 | Viewing sync must remove the configured API key and the credentials that it finds in an error text or a traceback before it stores or logs the text. | `miramedia/viewing_sync/redact.py`, `miramedia/viewing_sync/jellyfin/client.py`, `miramedia/viewing_sync/service.py`, `miramedia/scheduler_tasks/` |

REQ-SYS-116 in [system](domains/system.md) gives the rule for URLs in the log lines of the HTTP clients and the web server.

## Deployment hardening

| Control | Current state | Source |
|---|---|---|
| Process user | The container starts as root. The startup script fixes ownership and then runs the app as `miramedia`, user ID 1000. | `Dockerfile`, `scripts/startup.sh` |
| Synology process user | The compose file sets the user directly, without a root step. | `docker-compose.synology.yaml` |
| New privileges | `no-new-privileges` is set for the app and the database. | `docker-compose.yaml`, `docker-compose.synology.yaml` |
| Linux capabilities | The compose files use the Docker default set. | `docker-compose.yaml`, `docker-compose.synology.yaml` |
| Seccomp | The Synology file disables the seccomp profile. The standard file keeps the Docker default. | `docker-compose.synology.yaml`, `docker-compose.yaml` |
| Root filesystem | Docker default | `docker-compose.yaml` |
| Docker socket | Not mounted | `docker-compose.yaml`, `docker-compose.synology.yaml`, `docker-compose.dev.yaml` |
| Published ports | App on 8000 without TLS, BitTorrent on 6881 TCP and UDP | `docker-compose.yaml` |
| Database port | Not published in the standard file. The development file publishes 5433. | `docker-compose.yaml`, `docker-compose.dev.yaml` |

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-103 | The app process, the virtual display, and the message bus in the container must run as a user without root rights. | `scripts/startup.sh`, `Dockerfile` |
| REQ-SEC-104 | The production compose files must not publish the PostgreSQL port. | `docker-compose.yaml`, `docker-compose.synology.yaml` |
| REQ-SEC-105 | The compose files must not mount the Docker socket. | `docker-compose.yaml`, `docker-compose.synology.yaml`, `docker-compose.dev.yaml` |
| REQ-SEC-106 | The startup script must replace the placeholder token secret in a new configuration file with a random value. | `scripts/startup.sh` |
| REQ-SEC-107 | The startup check of the API process must stop the start when it cannot create the show, movie, torrent, completed, or image directory. It must also stop the start when it cannot write to the show, movie, completed, or image directory. It does not test other directories. See gap 11 in "Known gaps". | `run_filesystem_checks` in `miramedia/filesystem_checks.py`, `miramedia/main.py` |

The app does not end TLS connections.
An operator who opens the app to the internet needs a reverse proxy with HTTPS and an HTTPS value in `[misc] frontend_url`.
The development compose file sets `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET` and is not for production (`docker-compose.dev.yaml`).

## Supply chain

| ID | Requirement | Source |
|---|---|---|
| REQ-SEC-108 | Each GitHub Action from another repository must be pinned to a full commit hash. | `.github/workflows/ci.yml`, `.github/workflows/gates.yml`, `.github/workflows/release.yml` |
| REQ-SEC-109 | Each base image in the Dockerfile must be pinned by digest. | `Dockerfile` |
| REQ-SEC-110 | CI must install Python and web dependencies from the lock files with the frozen flags. The backend jobs must set `UV_FROZEN`, so that a later `uv` step does not change the lock file. | `.github/workflows/gates.yml`, `.github/workflows/ci.yml` |
| REQ-SEC-111 | CI must audit Python packages with a pinned version of `pip-audit` and must audit web packages at the high severity level. A finding in a web package does not fail the job. | `.github/workflows/ci.yml` |
| REQ-SEC-112 | Dependabot must check GitHub Actions, uv, Docker, and npm dependencies each week. | `.github/dependabot.yml` |
| REQ-SEC-127 | The repository must have a security policy with a private channel for vulnerability reports. | `SECURITY.md` |
| REQ-SEC-113 | A weekly job must compare the vendored subtitle plugins with their source and must open or update one issue when they differ. | `.github/workflows/vendored-plugins.yml`, `scripts/check_vendored_plugins.py` |
| REQ-SEC-114 | Each workflow must declare its permissions. The CI, gates, docs, and release workflows must start with read-only access to the repository content, and a job must add only the permission that it needs. | `.github/workflows/` |

### Owner policy

The owner applies these rules to dependencies and indexer sites:

- A dependency must have a release in the last 12 months and human commits in the last 6 months.
- A dependency must not have a maintenance-mode notice.
- The project can replace a dependency or own the code when no maintained package exists.
- Native mirrors must be first-party addresses of the site.

The dependency rules are a review policy. No CI step enforces them.
The mirror sets are in `miramedia/indexers/mirrors.py`.
Vendored subtitle plugins run inside the app process, so a maintainer must review each plugin update (`miramedia/subtitles/plugins/adapter.py`).

## Tests

| Area | Test files |
|---|---|
| Security headers and metrics access | `tests/test_security_headers.py`, `tests/test_metrics_auth.py` |
| Rate limits | `tests/test_rate_limit.py` |
| XML | `tests/test_xml_safety.py` |
| Archives | `tests/test_archive_adversarial.py`, `tests/test_archive_parent_containment.py`, `tests/test_archive_staging_io.py` |
| Paths | `tests/test_spa_fallback_assets.py`, `tests/test_path_containment.py`, `tests/test_torrent_path_containment.py`, `tests/test_torrent_paths_sanitize.py`, `tests/test_validate_media_path.py`, `tests/test_scan_resolve_security.py` |
| Stream binding | `tests/test_stream_file_binding.py`, `tests/test_streams_language_validation.py` |
| Outbound policy | `tests/test_webhook_destination_policy.py`, `tests/test_torrent_payload_fetch.py`, `tests/test_poster_download.py`, `tests/test_dns_pin_concurrency.py`, `tests/test_email_notification.py` |
| Release screening | `tests/test_malware_release_screening.py`, `tests/test_torrent_inspection_meaningful_video.py` |
| Subtitle limits | `tests/test_subtitle_bounded_decode.py`, `tests/test_subtitle_plugin_archive.py` |
| Secrets | `tests/test_settings_secret_masking.py`, `tests/test_settings_token_secret_api.py`, `tests/test_integration_test_models.py`, `tests/test_torrent_url_redaction.py`, `tests/test_indexer_log_redaction.py`, `tests/test_log_url_redaction.py` |
| Setup, sessions, and tokens | `tests/test_auth_bootstrap.py`, `tests/test_api_token_scopes.py`, `tests/test_auth_reset_revocation.py`, `tests/test_auth_cookie_secure.py`, `tests/test_oidc_client.py`, `tests/test_oauth_state.py` |
| Request ownership and shim key | `tests/test_requests_router_auth.py`, `tests/test_arr_shim_auth.py` |

## Known gaps

This public spec does not list security weaknesses that are not fixed. The maintainer keeps them in a private record.

The numbers are labels, not priorities.

### Access

1. Every verified user can stream every title while `[streams] enabled` is true, and can download every title while `[streams] downloads` is true. Both are true by default (`miramedia/streams/router.py`).
2. Most routes declare no token scope, and no route uses `playback:write` or `settings:write`. The effect is safe, because such a route refuses tokens, but a token cannot do most tasks (`miramedia/auth/token_scopes.py`).
3. No second login factor and no list of active sessions exist (`miramedia/auth/router.py`).

### Secrets

4. The Cloudflare API token field and the Firecrawl API key field in Settings, and the API key field in the dialog that edits an indexer, use a plain password input. They show the mask as hidden characters. A person who adds text to the mask saves a wrong credential (`web/src/app/(dashboard)/dashboard/system/settings/tabs/general-tab.tsx`, `web/src/components/providers/edit-indexer-dialog.tsx`).

### Outbound requests

5. The webhook client is complete, but no notification provider uses it (`miramedia/notifications/webhook_client.py`).

### Untrusted content

6. A naming template that reads an unknown attribute raises an error that the fallback code does not catch (`miramedia/naming.py`).

### Browser, limits, and proxy trust

No entry.

### Deployment and supply chain

7. The compose files use the `latest` image tag, so an update is not reproducible (`docker-compose.yaml`, `docker-compose.synology.yaml`).
8. The standard compose file uses the default database password that the public guide `web/content/docs/configuration/database.mdx` gives. The guide tells the operator to change it. The database port is not published (`docker-compose.yaml`).
9. The Synology compose file disables seccomp (`docker-compose.synology.yaml`).
10. The release workflow does not sign images and has no explicit step for a software bill of materials (`.github/workflows/release.yml`).
11. The startup check does not test named libraries, a separate path for incomplete downloads, or writes to the torrent directory when a separate completed path is set. The scheduler process does not run the check (`miramedia/filesystem_checks.py`, `miramedia/main.py`).

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-SEC-01 | Give each notification an audience and a state for each user. See FUT-NOTIF-02 in [notifications and events](domains/notifications-and-events.md#future-direction). | Candidate | Design 311 (local plan) |
| FUT-SEC-09 | Declare token scopes on the remaining routes, and add a command-line client that uses them. | Planned | Plans 470 and 516, Design 388 (local plans) |
| FUT-SEC-10 | Improve the session cache. | Candidate | Plan 697 follow-up (local plan) |
| FUT-SEC-11 | Add a registration switch to the Settings page. | Candidate | Plan 515 (local plan) |
| FUT-SEC-12 | Add an optional access limit for libraries and streams for each user. | Candidate | Plan 513 (local plan) |
| FUT-SEC-13 | Add a second login factor and a list of active sessions. | Candidate | Feature backlog (local plan) |
| FUT-SEC-14 | Connect the webhook client to a webhook notification provider. | Planned | Design 239 (local plan) |
| FUT-SEC-15 | Add private calendar subscriptions with a separate token for each user. | Candidate | Plans 320 and 365 (local plans) |
| FUT-SEC-16 | Let a superuser approve one release that the executable title check rejects. | Candidate | Design 536 (local plan) |
| FUT-SEC-17 | Let other clients use the Bazarr shim with a scoped token. | Candidate | Plan 568 (local plan) |
| FUT-SEC-18 | Define a tag policy for the images in the compose files. | Candidate | Plan 384 (local plan) |

[Roadmap](roadmap.md) gives the order of work across domains.

## Open questions

- Which session controls does a self-hosted app need?
- Can the Synology compose file use the default seccomp profile?
