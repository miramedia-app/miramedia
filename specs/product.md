# Product

| | |
|---|---|
| Status | Shipped |
| Owns | Vision, users and roles, capability map, user journeys, principles, non-goals, release history, glossary |
| ID prefix | PROD |
| Baseline | Version 1.2.0, `main` at commit `0933aa11`, plus the uncommitted changes in the working tree |

## What MiraMedia is

MiraMedia is a self-hosted media manager for movies and TV shows. It finds releases, downloads them, puts the files in a library, gets subtitles, and plays the files in the browser. It is for people who run their own server or NAS with Docker Compose. It does the work of Sonarr and Radarr in one application, and it also covers requests, indexer search, subtitles, and playback. It is a derivative of MediaManager and uses the AGPL 3.0 license. Sources: `README.md`, `web/content/docs/index.mdx`, `pyproject.toml`, `docker-compose.yaml`.

### The promise that no external service is necessary

A new installation can search, download, import, and play without a service that the operator must run or register for. The operator does not need Prowlarr, Jackett, qBittorrent, Bazarr, Seerr, or an API key.

The promise holds under this exact condition: the instance uses the shipped `config.example.toml`, or a file with the same `enabled` values. The code defaults alone do not give the same result.

| Native part | Default in code | Value in `config.example.toml` | Source of the default |
|---|---|---|---|
| Native indexer | Off | On | `miramedia/indexers/config.py` (`NativeIndexerConfig`) |
| Native torrent client | Off | On | `miramedia/torrents/config.py` (`NativeTorrentConfig`) |
| Native requests | Off | On | `miramedia/requests/config.py` (`NativeRequestsConfig`) |
| Metadata from TVmaze and Cinemeta | On | On | `miramedia/metadata/config.py` |
| Native subtitles | On | On | `miramedia/subtitles/config.py` |
| Streams and playback | On | On | `miramedia/streams/config.py`, `miramedia/playback/config.py` |

The container copies `config.example.toml` when no config file exists (`scripts/startup.sh`). A Docker installation without its own config file thus meets the condition.

Three limits apply to the promise:

- MiraMedia still calls public metadata, indexer, and subtitle sites on the internet.
- PostgreSQL 17 is necessary. `docker-compose.yaml` ships it as the `db` service.
- Three preloaded indexer sites (1337x, EXT, and Uindex) are behind Cloudflare protection. They return no results until the operator enables a solver. The solver is off by default (`miramedia/cloudflare/config.py`, `miramedia/indexers/sites/x1337.py`, `miramedia/indexers/sites/ext.py`, `miramedia/indexers/sites/uindex.py`).

## Users and roles

[Auth](domains/auth.md) owns the rules for accounts, sessions, and tokens. This section gives the product view.

| Role | How a person or client gets it | What it can do | Page areas | Route areas |
|---|---|---|---|---|
| Anonymous visitor | No session | Sign in. Create the first administrator while no account exists. Later, create an account only when `[auth] allow_registration` is on. Reset a password. | `/login`, `/login/setup`, `/login/signup`, `/login/forgot-password`, `/login/reset-password`, `/docs` | `/api/v1/health`, `/api/v1/features`, `/api/v1/static/image/{filename}`, and the login routes |
| Unverified user | Creates an account that no administrator approved | Sign in and see the "Account Pending Activation" page. Sign out. | `/login/verify` | Only the routes that accept unverified users |
| User | An administrator verifies the account, or creates it as verified | Browse and play the library, keep private watchlists, see Upcoming, request titles, read notifications, manage the own account and tokens | `/dashboard`, `/dashboard/shows`, `/dashboard/movies`, `/dashboard/watchlists`, `/dashboard/requests`, `/dashboard/notifications`, `/dashboard/account/settings` | Library reads, streams, playback, watchlists, own requests, notifications |
| Superuser | The setup page of a new install, a grant by another superuser, or an OIDC group | Everything a user can do, plus downloads, imports, encodes, prune, users, indexers, settings, status, and logs | All user pages, plus `/dashboard/torrents`, `/dashboard/imports`, `/dashboard/encodes`, `/dashboard/system/users`, `/dashboard/system/indexers`, `/dashboard/system/settings`, `/dashboard/system/status`, `/dashboard/system/logs` | All routes that use `current_superuser` |
| API token client | A user creates a token with the prefix `mm_` and one or more scopes | Only the routes that declare one of its scopes, with the rights of the owner | None | 20 route handlers that carry a scope mark |
| Bazarr | The operator sets the shim API key | Read the library in the Sonarr and Radarr format | None | The arr-compatible shim, see [subtitles](domains/subtitles.md) |

Notes on the roles:

- The UI calls a superuser "Admin" or "Administrator". The code name is `is_superuser` (`miramedia/auth/db.py`).
- "Verified" means that an administrator approved the account. It does not mean that a user proved the email address by a link.
- A new install has no account and no default login. The first visitor creates the administrator on the setup page (`/login/setup`), or a member of `[auth.openid_connect] admin_groups` logs in through the provider (`miramedia/auth/users.py`, `create_first_admin`).
- While requests are enabled, a regular user gets 403 from the direct add routes (`miramedia/auth/users.py`, `require_can_add_media`). The UI shows the add button only to superusers (`web/src/components/add-media-card.tsx`).
- A user can read the torrent list and the import queue through the API. Only a superuser can change them (`miramedia/torrents/router.py`, `miramedia/imports/router.py`).

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-001 | A route that needs an active user must return 401 when the request has no user or the authenticated user record is inactive. | `miramedia/auth/users.py` (`_current_user_dependency`) |
| REQ-PROD-002 | A route that needs a verified user must return 403 to an unverified user. | `miramedia/auth/users.py` (`_current_user_dependency`) |
| REQ-PROD-003 | A superuser route must return 403 when the authenticated user record is active and is not a superuser. | `miramedia/auth/users.py` (`_current_user_dependency`) |
| REQ-PROD-004 | The dashboard must send an unverified user to `/login/verify`. | `web/src/app/(dashboard)/layout.tsx` (`AuthGate`) |
| REQ-PROD-005 | The first administrator must be created only while no account exists. Startup must create no account. | `miramedia/auth/users.py` (`create_first_admin`), `miramedia/auth/db.py` (`create_first`) |
| REQ-PROD-006 | While requests are enabled, a regular user must get 403 from the direct add routes. | `miramedia/auth/users.py` (`require_can_add_media`) |

## Capability map

Default state values:

- **On**: works after a start with `config.example.toml`.
- **Off**: shipped, and the operator must turn it on.
- **Staged**: turned on in steps. The first step only reports.

| Capability | What the user gets | Native implementation | Optional external integration | Default state | Owner spec |
|---|---|---|---|---|---|
| Library | Shows, seasons, episodes, and movies with file status | Tables and pages in MiraMedia | None | On | [library](domains/library.md) |
| Upcoming | A calendar of releases for library titles | `miramedia/upcoming/` | None | On | [library](domains/library.md), page in [watchlists](domains/watchlists.md) |
| Metadata and discovery | Search, trending titles, descriptions, posters | TVmaze and Cinemeta, no key necessary | TMDB, TVDB | On | [metadata](domains/metadata.md) |
| Release search and scoring | One search across all sites, ranked by score | 16 preloaded sites with mirror failover | Prowlarr, Jackett, custom Torznab sites | On | [indexers](domains/indexers.md) |
| Search explanation (Diagnose) | The reason why each release was kept or dropped | `miramedia/indexers/explanation.py` | None | On, on demand | [indexers](domains/indexers.md) |
| Cloudflare bypass | Results from protected sites | `native` solver in the `-cf` image | `remote`, `byparr`, `flaresolverr`, `browser_run`, `firecrawl` | Off | [indexers](domains/indexers.md) |
| Downloads | Torrent and Usenet downloads with progress | Native torrent client | qBittorrent, Transmission, SABnzbd | On | [downloads](domains/downloads.md) |
| Automatic download | Missing items download on a schedule | Search each hour by default | Uses the configured indexers | On | [downloads](domains/downloads.md) |
| Release screening | Checks for fake and harmful releases | File-list and name checks, blocks by info-hash | None | On | [downloads](domains/downloads.md) |
| Quality upgrades | A better resolution for a movie that has a file | `miramedia/movies/quality_upgrades.py` | None | Off, pilot, movies only | [downloads](domains/downloads.md) |
| Release feeds | A record of what a feed would match | `miramedia/feeds/` | Prowlarr, Jackett, or Torznab feeds | Off, pilot, observe only | [feeds](domains/feeds.md) |
| Import | Finished files appear in the library with correct names | Hard link or copy, archive extraction | None | On, sweep each 5 minutes | [imports](domains/imports.md) |
| Library scan | Existing files join the library | Disk scan with match confidence | None | On demand. Automatic scan is off. | [imports](domains/imports.md) |
| Browser playback | Play in the browser with progress | Direct stream, HLS cache, download | None | On | [streaming and playback](domains/streaming-and-playback.md) |
| Subtitles | Subtitles for library files | 8 native providers without an account | Account and API-key providers, Bazarr | On | [subtitles](domains/subtitles.md) |
| Encode | Smaller or compatible library files | One shared profile, H.264, AAC, and MP4 by default | None | Off, preview first | [encode](domains/encode.md) |
| Prune | Old or watched files are deleted by rule | Rules, triggers, protections | None | Off, staged | [prune](domains/prune.md) |
| Watchlists and Watch Next | Private lists and a queue of next episodes | `miramedia/watchlists/` | None | On | [watchlists](domains/watchlists.md) |
| Requests | Users ask, superusers approve | Request queue and automatic fulfilment | Seerr (Overseerr or Jellyseerr) | On | [requests](domains/requests.md) |
| Viewing sync | A comparison of Jellyfin watch data with local progress | Dry-run reports | Jellyfin | Off, pilot, dry run only | [viewing sync](domains/viewing-sync.md) |
| Notifications and live events | Messages in the app, and live page updates | In-app list, server-sent events | Email, Gotify, ntfy, Pushover | In-app on, external off | [notifications and events](domains/notifications-and-events.md) |
| Accounts and access | Sign-in, roles, API tokens | Password login owned by MiraMedia | One OIDC provider | On. Self-registration is off. | [auth](domains/auth.md) |
| System status, logs, and updates | Storage, database, task, and delivery health | `miramedia/diagnostics/`, `miramedia/storage/`, `miramedia/logs/` | GitHub release check, Prometheus | On. Public metrics are off. | [system](domains/system.md) |

Sources for the defaults: `config.example.toml`, `miramedia/config.py`, and the `config.py` file of each module. [Configuration](configuration.md) lists every key.

## Main user journeys

Each step names the screen. **A > B** means: open A, then open B.

### First run and sign-in

Owner specs: [auth](domains/auth.md), [architecture](architecture.md).

1. On the host, start the Compose stack. The container runs the migrations. It creates no account.
2. Open MiraMedia. The app shows the setup page (`/login/setup`) while no account exists.
3. Enter an email and a password to create the administrator.
4. On the **Login** page (`/login`), sign in.
5. On **System > Settings** (`/dashboard/system/settings`), set the library paths and the frontend URL.
6. On **System > Users** (`/dashboard/system/users`), add the other users.

### Add a show and get its episodes

Owner specs: [library](domains/library.md), [metadata](domains/metadata.md), [downloads](domains/downloads.md).

1. On **Shows** (`/dashboard/shows`), select the add button.
2. On the add page (`/dashboard/shows/add`), search for the show or pick a trending title.
3. Select **Add**. The API accepts the job, and `add_show_task` gets the metadata in the background.
4. MiraMedia starts a search at once if continuous download is on for the show and the show is not skipped (`miramedia/scheduler_tasks/media.py`).
5. On the show page (`/dashboard/shows/[showId]`), check the wanted and skipped badges. Select a badge to change it. Specials are skipped by default.
6. `auto_download_missing_episodes_task` searches again on its schedule. The default interval is 1 hour.
7. A finished episode shows as downloaded on the show page. The season address (`/dashboard/shows/[showId]/[seasonId]`) redirects to this page.

### Search and download a release by hand

Owner specs: [indexers](domains/indexers.md), [downloads](domains/downloads.md).

1. As a superuser, open the title page and select **Search**. For one season or one episode, select its search icon.
2. In the download dialog, set the quality and codec filters, or write a custom query.
3. Read the result table. It shows the title, quality, size, seeders, score, and indexer.
4. Optional: select **Diagnose** to see why releases were kept or dropped. Diagnose downloads nothing.
5. Select **Download** on one result.
6. Follow the progress on **Torrents** (`/dashboard/torrents`).

To use a magnet link or a `.torrent` file, open **Torrents**, select **Add Torrent**, then **Parse Torrent**, then **Review & Download** (`web/src/components/torrents/add-torrent-dialog.tsx`).

### A finished download becomes a library file

Owner spec: [imports](domains/imports.md). This journey has no manual step.

1. On **Torrents**, the download reaches the finished state. `detect_finished_downloads_task` finds it.
2. `import_all_movie_torrents_task` and `import_all_show_torrents_task` run every 5 minutes by default.
3. MiraMedia extracts supported archives and matches each video to a title.
4. It creates a hard link in the library. When a hard link is not possible, it copies the file.
5. Each file gets an import status: `imported`, `pending`, `failed_no_match`, `failed_io`, or `ambiguous` (`miramedia/file_status.py`).
6. With `[misc] cleanup_after_import` on, MiraMedia removes the torrent and its download data. The library file stays. SABnzbd keeps the files of a completed job.
7. The title page shows the file, and the play icon becomes available.

### Recover a failed import

Owner spec: [imports](domains/imports.md).

1. On **Dashboard** (`/dashboard`), a banner reports failed imports. Select **Review**.
2. On **Imports** (`/dashboard/imports`), filter by **Review**, **Retry**, or **Done**.
3. Select **Map** to open the "Manually map files" dialog. Assign each file to a movie or an episode, then apply the mapping.
4. As an alternative, select **Retry**, or ignore the item.
5. If you do nothing, MiraMedia retries by itself with a delay that doubles to a maximum of 120 minutes. A file with no match causes no more retries after 5 attempts and waits for a manual map. An I/O failure continues to retry.

### Scan an existing library

Owner spec: [imports](domains/imports.md).

1. On the host, put a `.mmignore` file in each folder that the scan must skip.
2. On **Imports**, select **Scan**.
3. Check the destination of each found item. Select the destination to open the "Choose destination" dialog and pick a different title.
4. Select **Import** for one item or for a selection.
5. Ignore the items that do not belong in the library.
6. To undo an ignore, open **System > Status > Ignored Imports** and select **Stop ignoring**.

### Play in the browser with subtitles

Owner specs: [streaming and playback](domains/streaming-and-playback.md), [subtitles](domains/subtitles.md).

1. On a title page, select the play icon of an imported file.
2. The player dialog opens (`web/src/components/video-player-dialog.tsx`). It selects direct play when the browser can decode the file.
3. Select a subtitle track in the player. MiraMedia converts SRT files to WebVTT.
4. Close the player. MiraMedia saves the position. The dashboard shows the title in **Continue Watching**.
5. When playback reaches completion, the item becomes watched.
6. If the browser cannot play the file, download it from the same dialog.

A superuser selects **Subtitles** on the title page to search for a missing subtitle.

### Request a title and approve it

Owner spec: [requests](domains/requests.md).

1. As a user, find the title on the add page of **Shows** or **Movies**, and select **Request**.
2. In the request dialog, set **Preferred Quality** and an optional note. Submit the request.
3. As a superuser, open **Requests** (`/dashboard/requests`) and select **Approve** or **Reject**.
4. An approval starts `fulfill_approved_requests_task` at once. The task also runs every 2 hours by default.
5. The user sees the state of the own requests on **Requests**. A request becomes downloaded when a file exists.

### Keep a watchlist and use Watch Next

Owner spec: [watchlists](domains/watchlists.md).

1. On **Watchlists** (`/dashboard/watchlists`), select **Add Watchlist**, write a name, and select **Create**.
2. On a title page, open the watchlist dialog and select the lists for the title.
3. On the list page (`/dashboard/watchlists/[watchlistId]`), see and change its items.
4. On **Watch Next** (`/dashboard/watchlists/watch-next`), see the next episode for each started show. Select play or resume, or set the watched state.
5. On **Upcoming** (`/dashboard/watchlists/upcoming`), see the releases of the next 30 days by default.

### Encode a library with a preview first

Owner spec: [encode](domains/encode.md).

1. On **System > Settings > Encodes**, set the shared profile.
2. In the encode preview card, select **Preview encodes**. The preview changes no file.
3. Compare stored preview reports when you change the profile.
4. Turn on **Native Encodes** and save.
5. On **Encodes** (`/dashboard/encodes`), select **Scan** to queue the files that do not match the profile.
6. Use **Pause**, **Resume**, cancel, and retry on the same page.
7. MiraMedia replaces a library file only after it verifies the new output.

### Prune with a preview first

Owner spec: [prune](domains/prune.md).

1. On **System > Settings > Libraries**, go to **Prune Settings** and turn on **Automatic Prune**.
2. Under **Rules**, set at least one rule. Under **Deletion Triggers**, turn on at least one trigger. Save.
3. On the settings sheet of a title that you want to keep, set **Keep forever**.
4. Under **Preview**, read the list of titles that the next run selects. Select **Run now** to record a preview run.
5. Turn on **Delete files**, confirm the dialog, and save. From this point, runs delete files. There is no recycle bin.

### Check the system status

Owner spec: [system](domains/system.md).

1. Open **System > Status** (`/dashboard/system/status`).
2. Read the tabs **Storage**, **Database**, **Scheduled Tasks**, **Notifications**, and **Encodes**. These tabs are read-only.
3. On **Blocked Releases** and **Ignored Imports**, remove an entry if it is wrong.
4. For more detail, open **System > Logs** (`/dashboard/system/logs`).

## Product principles

These rules bind every future feature. Each rule is a requirement. Code or CI enforces most rules. The evidence column says so when a rule is a policy that a person applies in review.

### Owner policies

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-010 | A seeded indexer mirror must be a domain that the site operator owns. MiraMedia must not seed a third-party proxy, because a proxy can change magnet links. | Owner policy, applied in review. Result in `miramedia/indexers/seed.py` (`_RETIRED_MIRRORS`) |
| REQ-PROD-011 | The seed step must remove retired sites and retired mirrors, and must keep the order and the disabled state that the user set. One exception applies. When the active address is a retired mirror and no other mirror is enabled, the step enables the default mirror again. | `miramedia/indexers/seed.py` |
| REQ-PROD-012 | A superuser must not be able to delete a seeded mirror. The superuser can disable it, and can add and delete own mirrors. The active mirror must stay present and enabled, so it cannot be disabled or deleted. | `miramedia/indexers/mirror_state.py` |
| REQ-PROD-013 | A new dependency must have an active maintainer. When a dependency loses its maintainer, the project must replace it or own the code. | Owner policy, applied in review. Comments in `pyproject.toml` |
| REQ-PROD-014 | CI must check the vendored subtitle plugins against their upstream on a weekly schedule. | `.github/workflows/vendored-plugins.yml`, `scripts/check_vendored_plugins.py` |

### Native first

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-020 | The shipped example config must enable the native indexer, the native torrent client, and native requests. | `config.example.toml` |
| REQ-PROD-021 | Every external integration in the capability map must be optional and off by default. The update check, which reads GitHub releases, is the exception. The built-in metadata and subtitle sources are not in this group. They call public sites and are on by default. | `miramedia/indexers/config.py`, `miramedia/torrents/config.py`, `miramedia/requests/config.py`, `miramedia/notifications/config.py`, `miramedia/updates/config.py` |
| REQ-PROD-022 | One failed search source must not stop the results of the other sources. | `web/content/docs/configuration/indexers.mdx` |

### Limits for untrusted input

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-030 | Archive extraction must refuse more than 10,000 entries or more than 50 GiB of expanded data. | `miramedia/imports/archive_extraction.py` (`MAX_ARCHIVE_ENTRIES`, `MAX_EXPANDED_BYTES`) |
| REQ-PROD-031 | A torrent release name that contains one of 12 executable file extensions as a separate word must be refused. | `miramedia/torrents/parsing.py` (`is_malware_release_title`), `miramedia/torrents/service.py` |
| REQ-PROD-032 | The content check must refuse a torrent when it finds no meaningful video in the file list. | `miramedia/torrents/inspection.py` (`has_meaningful_video`) |
| REQ-PROD-033 | The application must not use a token secret that is the placeholder or has fewer than 32 characters. Startup stops, or with `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET=1` the process uses a random secret. In the container, `scripts/startup.sh` first replaces the placeholder in the config file with a random value. | `miramedia/auth/config.py`, `scripts/startup.sh` |

### Destructive work is off by default and has a preview

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-040 | Prune and native encode, which delete or replace library files by rule, must be off by default. Two other paths are always available. A user can delete files or move a title, and an import replaces a file that has the same target name and a different size. | `miramedia/prune/config.py`, `miramedia/encode/config.py`, `miramedia/imports/files.py` (`import_file`) |
| REQ-PROD-041 | Prune must delete files only when `[prune] apply` is on. That key needs `enabled`, at least one trigger, and at least one rule. | `miramedia/prune/config.py` (`PruneConfig.validate_policy`) |
| REQ-PROD-042 | Prune and native encode must each give a preview that changes no library file. A manual delete, a library move, and an import have no such preview. | `web/content/docs/features/encode.mdx`, `web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx` |

These rules cover library files. `[misc] cleanup_after_import` is on by default and removes download data after an import.

### Observe before acting

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-050 | Release feeds must record decisions only. They must not start a download. | `miramedia/feeds/service.py` |
| REQ-PROD-051 | Viewing sync must report proposals only. It must not write watch state. | `miramedia/viewing_sync/service.py` |
| REQ-PROD-052 | Diagnose must not start a download. | `miramedia/indexers/explanation.py` |
| REQ-PROD-053 | When `[misc] csp_enabled` and `[misc] csp_enforce` are true, the application must send the content security policy as an enforced policy. | `miramedia/config.py`, `miramedia/core/security_headers.py` |

### Keep the files and the choices of the user

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-060 | A quality upgrade must keep the old file. This is true with the default file name template. A template without `{suffix}` or `{quality}` can give both files the same name, and the import then replaces the old file. See [Product gaps](#product-gaps). | `miramedia/movies/quality_upgrades.py`, `web/content/docs/configuration/quality-upgrades.mdx` |
| REQ-PROD-061 | **Keep forever** on a title must protect its files from prune. | `web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx`, [prune](domains/prune.md) |

### Do not guess

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-070 | An ambiguous movie import must not pick a file by itself. It is ambiguous when the second video has at least 80 percent of the size of the largest video. A person resolves it on the Imports page. The import sweep still checks it again on a schedule and imports it when the files are no longer ambiguous. An episode import has no such check and takes the first video that matches. | `miramedia/movies/service.py`, `miramedia/file_status.py`, `web/content/docs/user-guide/importing-media.mdx` |
| REQ-PROD-071 | A library scan must not import by itself by default. When the operator enables automatic import, the default minimum confidence must be 0.9. | `miramedia/config.py` (`auto_import_on_scan`) |
| REQ-PROD-072 | A file with the status `failed_no_match` must not cause an automatic retry after 5 attempts. The file still gets a new attempt when another file of the same torrent causes a retry. | `miramedia/file_status.py` (`can_auto_retry_import`), `miramedia/torrents/service.py` (`is_due_for_retry`) |
| REQ-PROD-073 | The Status page must show an unknown value as unknown. It must not show it as healthy or as zero. Exception: the Database tab shows some failed queries as zero. See [Product gaps](#product-gaps). | `miramedia/storage/states.py`, `web/content/docs/user-guide/admin-tasks.mdx` |

### Default-deny access and private user data

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-080 | A route that needs a user and has no scope mark must return 403 to a valid API token. A route with the session-only mark also returns 403. An interactive route and an invalid token give 401. A public route ignores the token. | `miramedia/auth/token_scopes.py` (`enforce_api_token_scopes`) |
| REQ-PROD-081 | A request of another user must look absent. A read, an update, or a delete must return 404 to a user who is not the owner or a superuser. Approve and reject return 403 to a regular user. The request count of a regular user must include only the requests of that user. | `miramedia/requests/router.py` (`_authorize_owner`) |
| REQ-PROD-082 | Watchlists and watch state must belong to one user. | `miramedia/watchlists/router.py`, `web/content/docs/user-guide/watchlists.mdx` |
| REQ-PROD-083 | Feed records must not hold secrets in URLs. The code must store only the scheme, the host, and a fingerprint of a download URL. It must store a provider GUID that is a URL or a magnet link as a fingerprint. | `miramedia/feeds/redact.py`, `miramedia/feeds/repository.py` |

### Safe operation

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-090 | Each background task must be safe to repeat. DBOS runs an interrupted job again from the start, for at most 3 recovery attempts. It does not repeat a job that ended with an exception. | `CLAUDE.md`, `miramedia/task_runtime.py`, [background jobs](background-jobs.md) |
| REQ-PROD-091 | Work that must finish after a cancelled caller must run in an owned task. File deletes and moves that a user starts follow this rule. | `miramedia/owned_tasks.py`, `CLAUDE.md` |
| REQ-PROD-092 | Code must release its database session before slow external I/O. Some paths do not. See [Product gaps](#product-gaps). | `miramedia/database/__init__.py` (`release_session_before_external_io`), `CLAUDE.md` |
| REQ-PROD-093 | The product must have a deployment profile for a NAS with about 2 GB of RAM. | `docker-compose.synology.yaml`, `web/content/docs/installation/synology.mdx` |
| REQ-PROD-094 | The default image must not include Chromium. A separate `-cf` image must include it. | `Dockerfile`, `.github/workflows/release.yml` |
| REQ-PROD-095 | A settings save must compare the revision that the server read at its start with the stored revision, so that two saves at the same time cannot overwrite each other. The save that writes second gets 409. The check does not see changes from before the save started. See [Product gaps](#product-gaps). | `miramedia/settings/mutation.py`, `miramedia/settings/router.py`, `web/content/docs/configuration/index.mdx` |
| REQ-PROD-096 | A saved settings change must reach every worker without a restart, except for the keys that [configuration](configuration.md) lists under "Keys that need a restart". A reconcile loop with an interval of 30 seconds must cover a missed event. | `miramedia/settings/reload.py` (`RECONCILE_INTERVAL_SECONDS`) |

### Quality of the product and the docs

| ID | Requirement | Evidence |
|---|---|---|
| REQ-PROD-100 | The default test suite must run without a database. A separate CI job must test against PostgreSQL. | `CLAUDE.md`, `.github/workflows/gates.yml` |
| REQ-PROD-101 | Each new feature must have a guide in the same change. | `CLAUDE.md`, `CONTRIBUTING.md` |
| REQ-PROD-102 | Each application page must have a documentation screenshot scene. The three redirect pages and the docs pages are exceptions. | `web/scripts/screenshots/coverage.mjs`, `.github/workflows/gates.yml` |
| REQ-PROD-103 | `pyproject.toml` must be the only source of the version. All copies must match it. | `tests/test_version.py`, `miramedia/version.py` |
| REQ-PROD-104 | The API client of the frontend must be generated from the OpenAPI file. Event streams, the log export, web vitals, and the video player call the API without this client. | `Makefile`, `web/public/openapi.json` |
| REQ-PROD-105 | The UI must work on phones. Touch targets must be at least 44 px, and pages must not scroll sideways. Some small controls are below 44 px. See [Product gaps](#product-gaps). | `web/AGENTS.md`, `web/src/components/nav/mobile-tab-bar.tsx` |

## Non-goals and stated limits

| Limit | Detail | Evidence |
|---|---|---|
| No self-update | MiraMedia reports a new release. The operator updates the containers on the host. | `web/content/docs/configuration/updates.mdx` |
| No download from feeds | Feeds record decisions. The native scrapers are not feed sources. | `web/content/docs/configuration/release-feeds.mdx`, `miramedia/feeds/service.py` |
| No write from viewing sync | The sync does not change local or Jellyfin state, and it creates no users. | `miramedia/viewing_sync/service.py` |
| Quality upgrades for movies only | Shows have no upgrade path. | `web/content/docs/configuration/quality-upgrades.mdx` |
| No recycle bin for prune | A deleted file cannot be restored from MiraMedia. | `web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx` |
| Prune uses local watch history only | It does not call viewing sync or a media server. | `CLAUDE.md`, `web/src/app/(dashboard)/dashboard/system/settings/tabs/prune-settings.tsx` |
| Native encode only | No external encoder, no tone mapping, and no embedded subtitle streams in the output. | `web/content/docs/features/encode.mdx` |
| Browser playback is not guaranteed | It depends on the codecs of the browser. Download is the fallback. | `web/content/docs/features/streaming.mdx` |
| Archive formats | ZIP, TAR, TAR.GZ, TAR.BZ2, GZIP, and BZIP2 work. RAR, 7z, FreeArc, TAR.XZ, and ZIP64 do not. | `miramedia/imports/archive_extraction.py` |
| Hard links need one file system | Different mounts cause a copy, which needs more disk space. | `web/content/docs/installation/docker.mdx` |
| Status is not a repair tool | It does not repair, back up, or restore data. | `web/content/docs/user-guide/admin-tasks.mdx` |
| Diagnose scope | It does not explain specials, and it covers one season or one episode at a time. | `miramedia/indexers/explanation.py` |
| Bazarr shim is read-only | It has no SignalR support and accepts no library change. | `miramedia/subtitles/arr_shim/auth.py`, [subtitles](domains/subtitles.md) |
| One OIDC provider | There is no page to link an existing account. | `web/content/docs/configuration/authentication.mdx` |
| Preloaded sites stay | A user can disable a preloaded indexer site but cannot delete it. | `web/content/docs/configuration/indexers.mdx` |
| Python 3.13 only | The libtorrent wheel supports only this version. | `pyproject.toml` |
| A URL prefix needs a rebuild | The base path is fixed when the image is built. | `web/content/docs/advanced-features/url-prefix.mdx` |
| No rolling image tag | Images come only from release tags. The `-cf` image has no `latest` tag. | `.github/workflows/release.yml`, `web/content/docs/installation/docker.mdx` |
| Downgrade floor | The first squashed migration is the lowest supported schema revision. | `web/content/docs/contributing-to-miramedia/developer-guide.mdx` |

## Release history

Tag `v1.0.0` exists and has no release commit. All dates are the commit dates.

| Version | Date | Headline |
|---|---|---|
| 1.0.1 | 2026-06-21 | Pinned FastAPI, published image for the Synology compose file |
| 1.0.2 | 2026-06-22 | Version display, native-architecture builds, repair of ghost imports |
| 1.0.3 | 2026-06-29 | Import, indexer, docs, and NAS fixes |
| 1.0.4 | 2026-07-01 | Movie search rejects TV episodes, delete is safe to repeat |
| 1.0.5 | 2026-07-05 | Main-title search fallback, OpenAPI check in CI |
| 1.0.6 | 2026-07-07 | Media information and TV-marker fixes |
| 1.0.7 | 2026-07-12 | Hardening, tests, live-event cleanup |
| 1.0.8 | 2026-07-12 | CI gates, config and startup hardening |
| 1.0.9 | 2026-07-13 | OIDC, safe archive imports, settings revision check, PostgreSQL in CI |
| 1.0.10 | 2026-07-13 | Archive hardening, one imports list |
| 1.0.11 | 2026-07-14 | Database session release, OAuth cookie state |
| 1.0.12 | 2026-07-26 | Bazarr shim, auth and session hardening |
| 1.0.13 | 2026-07-27 | Import and stream reliability, indexer hardening |
| 1.0.14 | 2026-08-01 | Media and HLS reliability, frontend performance |
| 1.0.15 | 2026-08-05 | Media, import, and auth hardening, browser tests |
| 1.1.0 | 2026-08-13 | Private watchlists, playback sync |
| 1.1.1 | 2026-08-22 | Hardening, scheduler and service refactors, CI supply chain |
| 1.1.2 | 2026-08-29 | Scoped API tokens, observe-only feeds, diagnostics, viewing sync, quality upgrades |
| 1.1.3 | 2026-08-31 | Fix for the import of finished torrents |
| 1.1.4 | 2026-09-01 | Search across pages, iOS playback fixes |
| 1.1.5 | 2026-09-04 | Indexer mirror failover, source hash tracking |
| 1.1.6 | 2026-09-08 | Torrent completion gate, decoy screening |
| 1.1.7 | 2026-09-26 | Rejection of executable payloads |
| 1.2.0 | 2026-12-16 | Library prune and encodes, own auth, DBOS, Status page, Fumadocs 17 |

Four commits follow 1.2.0 on `main`. They illustrate the guides, attach the compose and config files to each release, extend Diagnose to shows, automate the documentation screenshots, and keep the Next.js reminder block in `web/AGENTS.md`. The working tree also holds uncommitted work on import retry limits and payload inspection.

### Themes over time

1. **Install and match correctly (1.0.1 to 1.0.6).** Image, NAS, and matching fixes.
2. **Harden and gate (1.0.7 to 1.0.15).** Safe archives, OIDC, settings revisions, session release, and CI gates. The Bazarr shim is the main new feature.
3. **Personal use and pilots (1.1.0 to 1.1.2).** Watchlists, watched state, API tokens, and three pilots.
4. **Trust the download (1.1.3 to 1.1.7).** Finished-torrent handling, mirrors, source hashes, and decoy screening.
5. **Own the stack and manage the disk (1.2.0).** Own auth, DBOS, prune, encodes, and Status.

## Glossary

All specs use these names. The names follow the UI and the docs.

| Term | Meaning |
|---|---|
| Alternative title | Another name of a show that search and matching accept. |
| API token | A personal credential with the prefix `mm_`, limited by scopes. |
| Block, blocked release | An info-hash that MiraMedia refuses to download. Some code and docs say "deny-list". |
| First administrator | The first superuser, created on the setup page or by a provider login while no account exists. |
| Candidate | A possible match for a scanned item, or a release that a search considers. |
| Cloudflare bypass | The shared solver that gets a session for a protected site. |
| Codec option | A named codec tier with keywords and a score. |
| Confidence | The match score of an import or manual-add candidate. |
| Continue Watching | The dashboard row of titles with saved progress. |
| Continuous download | The scheduled search that downloads missing items. It has a global default and an override per title. |
| Custom list | A private watchlist that a user names. |
| Decoy | A release that carries malware or a dummy file in place of the video. |
| Diagnose | The search explanation that shows why releases were kept or dropped. |
| Download client | The program that downloads: native, qBittorrent, Transmission, or SABnzbd. |
| Dry run | A run that records its result and changes nothing. |
| Encode | The conversion of an imported file to the shared profile. |
| Feed | A list of recent releases from an indexer. |
| Flag rule | A score change that depends on an indexer flag, for example freeleech. |
| Hard link | A second name for the same file data. Imports use it to prevent a copy. |
| Ignored import | An item that library scans skip until a superuser selects **Stop ignoring**. |
| Import | The match of finished files to titles, and their placement in the library. |
| Import status | The result per file: `imported`, `pending`, `failed_no_match`, `failed_io`, or `ambiguous`. |
| Indexer | A source of releases: native, Prowlarr, or Jackett. |
| Indexer site | One site or Torznab endpoint of the native indexer. It is preloaded or custom. |
| Info-hash | The identifier of the content of a torrent. |
| Integrity audit | The optional SHA1 check of imported files. |
| Keep forever | The option per title that protects files from prune. |
| Library | A named root folder for shows or movies. |
| Library scan | A walk through the library folders that finds media without a match. |
| Mirror | An alternative first-party address of an indexer site. It is seeded or user-added. |
| Movie | A title with files and no seasons. |
| OIDC | OpenID Connect. Login through an external identity provider. |
| Pilot | A shipped feature that is off by default and has no settings page. |
| Playback progress | The saved position of a user in a file. |
| Preview | A report of what an action would do. |
| Prune | The optional deletion of old or watched library files. |
| Quality option | A named resolution tier with keywords and a score. |
| Quality upgrade | A download of a better resolution for a movie that already has a file. |
| Release | One downloadable version of a title. In update text, a version of MiraMedia. |
| Request | A user asks for a title. A superuser or a setting approves it. |
| Review, Retry, Done | The three groups of the **Imports** page. |
| Rule set | A group of title rules and flag rules that applies to selected libraries. |
| Scope | One permission of an API token. |
| Score | The total points that rank a release. |
| Season | A group of episodes. |
| Season pack | One release that holds a whole season. |
| Seerr | Overseerr or Jellyseerr. |
| Show | A TV title with seasons and episodes. |
| Skipped, wanted | Automatic download ignores a skipped item and searches for a wanted item. |
| Solver | The backend that passes a Cloudflare challenge. |
| Special | An episode of season 0. |
| Status | The system page for storage, database, tasks, notifications, encodes, blocks, and ignored imports. |
| Superuser | A user with administrator rights. |
| Title | A show or a movie. |
| Title rule | A score change that depends on words in a release name. |
| Torznab | The search protocol of custom indexer sites. |
| Upcoming | The release calendar in **Watchlists**. |
| Variant | A free tag that lets two files of the same quality exist together. |
| Verified | An account that an administrator approved, or that OIDC login marked as verified. |
| Viewing sync | The dry-run comparison of Jellyfin watch data with local progress. |
| Watch Next | The queue of the next episode for each started show of a user. |
| Watched | The finished state of a movie or an episode for one user. |
| Watchlist | A private list of titles for one user. |

## Known gaps

### Conflicts between the docs and the code

| Document | What it says | What the code does |
|---|---|---|
| `README.md` | **System > Updates** is a page. | Updates is a tab of **System > Settings** (`web/src/app/(dashboard)/dashboard/system/settings/page.tsx`). |
| `README.md` and `web/content/docs/contributing-to-miramedia/developer-guide.mdx` | The frontend uses TanStack Table, react-hook-form, and zod. | `web/package.json` has none of them. |
| `README.md` | Native parts are enabled by default. | This is true only with `config.example.toml`. The code defaults are off. |
| `web/content/docs/index.mdx` | The feature name is "Auto-update". | The name is wrong. MiraMedia checks and notifies only (`miramedia/updates/config.py`). |
| `web/content/docs/configuration/authentication.mdx` | The six token scopes give broad access. | 20 route handlers accept a token. No handler uses `playback:write` or `settings:write`. |
| `web/content/docs/user-guide/requesting-media.mdx` | Approved requests are fulfilled every 2 hours. | An approval also starts the task at once (`miramedia/requests/router.py`). |
| `web/content/docs/user-guide/importing-media.mdx` | Due imports retry automatically. | A file with no match stops after 5 attempts (`miramedia/file_status.py`). |
| `config.example.toml` | Continuous download searches for upgrades. | Upgrades need `quality_upgrades`, which is off (`miramedia/config.py`). |
| `.env.example` | Metrics are at `/metrics`. | The route is `/api/v1/metrics` (`miramedia/main.py`). |

### Product gaps

- The message for a refused release says "Diagnostics", but the page is now **Status** (`miramedia/torrents/screening.py`).
- When watchlists are off, the phone tab bar shows **Torrents** to every user, although it is a superuser page (`web/src/components/nav/mobile-tab-active.ts`).
- The browser does not send a settings revision. A save from an old browser tab can overwrite the newer change of another administrator without notice (`miramedia/settings/router.py`).
- An import can replace a library file that has the same target name and a different size. `import_file` in `miramedia/imports/files.py` overwrites by default, and the import gives no preview.
- The three pilots (quality upgrades, release feeds, and viewing sync) have no settings page. The operator must edit the config file and restart.
- With a `[misc.naming] movie_file_format` that gives both files the same name, a quality upgrade replaces the old file. This needs an equal extension and a different size. The settings do not check the template (`miramedia/naming.py`).
- When the connection query fails, the Database tab shows `0` connections. A table size that the database does not return also becomes 0 (`miramedia/diagnostics/database.py`).
- Some paths keep a database session open during external I/O. Examples are the site test stream (`miramedia/indexers/router.py`), the subtitle search after an automatic import (`miramedia/imports/tasks.py`), and the Seerr actions (`miramedia/requests/sync.py`).
- On touch screens, small buttons and the small select are 40 px high, extra-small buttons are 36 px, and the switch is smaller (`web/src/components/ui/button.tsx`). The sideways scroll test opens 14 URLs, not every page (`web/e2e/mobile-layout.spec.ts`). See [frontend](frontend.md).

### Not verified

- This spec comes from code and docs. No journey was run in a live instance.
- The two owner policies in REQ-PROD-010 and REQ-PROD-013 have no public policy document. The repository shows only their results.

## Future direction

[Roadmap](roadmap.md) has the full list across all domains. This section records signals only. It sets no priority and no date.

- **Stated in the repository** means that code or docs name the item.
- **Inferred from the trend** means that recent releases point to it, and no record promises it.

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-PROD-01 | Add settings and a control per movie for quality upgrades. Today the pilot has one global key. | Planned | Stated in the repository: `web/content/docs/configuration/quality-upgrades.mdx`. Design 309 (local plan) |
| FUT-PROD-02 | Add quality upgrades for shows. The retain-all rule for files continues to apply. | Planned | Inferred from the trend. Design 309 (local plan) names a later slice for shows. |
| FUT-PROD-03 | Add a page to browse feed items and their recorded decisions. | Planned | Stated in the repository: `web/content/docs/configuration/release-feeds.mdx` |
| FUT-PROD-04 | Support other media servers in viewing sync. The config is already neutral to the connector. | Candidate | Stated in the repository: `miramedia/viewing_sync/config.py` |
| FUT-PROD-05 | Add a webhook notification provider. The signed envelope, the destination policy, and the delivery client exist, and no provider calls them. | Planned | Stated in the repository: `miramedia/notifications/webhook_client.py`, `miramedia/notifications/envelope_signing.py`, `miramedia/notifications/destination_policy.py` |
| FUT-PROD-06 | Enforce the content security policy by default. | Planned | Stated in the repository: `miramedia/config.py` (`csp_enforce`) |
| FUT-PROD-07 | Support a Python version above 3.13 when libtorrent wheels exist for it. | Candidate | Stated in the repository: `pyproject.toml` |
| FUT-PROD-08 | Reduce the validation cost of long show and movie lists. | Candidate | Stated in the repository: `PERF TODO` in `miramedia/shows/service.py` and `miramedia/movies/service.py` |
| FUT-PROD-09 | Declare API token scopes on more routes, so that each scope has a use. | Planned | Inferred from the trend: `miramedia/auth/token_scopes.py` |
| FUT-PROD-10 | Move a pilot to the Settings page when the owner accepts it as a full feature. | Proposal | Inferred from the trend: `web/src/app/(dashboard)/dashboard/system/settings/page.tsx` |
| FUT-PROD-11 | Extend the checks for fake releases and stuck imports. | Proposal | Inferred from the trend: `miramedia/torrents/inspection.py`, `miramedia/file_status.py` |

### Owner decisions

These items are not approved work. Do not implement them without a decision of the owner.

- An automatic download from release feeds. Designs 536 and 568 (local plans) keep feeds observe-only.
- Writes from viewing sync, to MiraMedia or to a media server.
- Deletion of the old file after a quality upgrade. Design 568 (local plan) keeps all files.

### Open questions

- Must the code defaults of the native parts match `config.example.toml`, so that the promise does not depend on the file?
- Must the two owner policies have a public page in the contributor docs?
