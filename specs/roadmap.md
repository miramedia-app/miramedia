# Roadmap

| | |
|---|---|
| Status | Direction only. The owner did not approve an order, a date, or a version for the items here. |
| Owns | Future direction across all domains |
| ID prefix | ROAD |
| Baseline | Version 1.2.0, `main` at commit `0933aa11`, plus the uncommitted changes in the working tree |

## How to read this roadmap

This file collects the future direction of the whole product. Each spec owns the full text of its own items. This roadmap groups them, shows what depends on what, and names the decisions of the owner.

A future item has one of three status values:

| Status | Meaning | Items |
|---|---|---|
| Planned | A design exists, and a part of it is in the code or in the working tree. The item is a remaining part of that design. The owner set no date for it. | 44 |
| Candidate | A design, a plan, or a recorded idea exists. No part of it is in the code. | 150 |
| Proposal | No earlier record exists. A spec writer suggests the item because the code shows a gap. | 46 |

The items come from these sources:

- The "Future direction" section of each spec. It has 240 items in total.
- Design documents and plans in local folders. Git ignores most of these files, so this roadmap states the content and gives only the name, for example Design 319 (local plan).
- The "Known gaps" section of each spec, for the defects.

Several specs can list the same work from their own point of view. The roadmap keeps each ID and groups the related IDs in one theme.

This roadmap does not decide these points:

- Priorities, dates, and version numbers. The owner sets them.
- The answers in the owner decision register.
- The horizons. They are a proposal for the owner to confirm.
- The behavior of a feature. The owner spec has the requirements.

## Where the product is now

Version 1.2.0 is a complete media manager for one household server. [Product](product.md) has the full capability map.

| State | Capabilities |
|---|---|
| Shipped and on with `config.example.toml` | Library, metadata without a key, release search, Diagnose, native downloads, automatic download, release screening, import, browser playback, native subtitles, watchlists, Watch Next, Upcoming, requests, in-app notifications, accounts, Status, logs, update check |
| Shipped and off by default | [Encode](domains/encode.md), [prune](domains/prune.md), automatic library scan, integrity audit, Cloudflare bypass, OpenID Connect, self-registration, public metrics |
| Optional integrations, off by default | qBittorrent, Transmission, SABnzbd, Prowlarr, Jackett, TMDB, TVDB, Seerr, Bazarr, email, Gotify, ntfy, Pushover |
| Staged | See the next table |

| Staged feature | What works now | What is missing |
|---|---|---|
| [Release feeds](domains/feeds.md) | Off by default. The pilot polls feeds and records decisions. It only observes. | A page, a measure of accuracy, and more sources |
| [Viewing sync](domains/viewing-sync.md) | Off by default. The pilot compares Jellyfin with local progress as a dry run. | A page, settings, and correct episode matches |
| [Quality upgrades](domains/downloads.md) | Off by default. The pilot gets a better resolution for a movie and keeps the old file with the default file name template. | A settings page, controls for each movie, and shows |
| [API token scopes](domains/auth.md) | Six scopes exist, and 20 route handlers accept a token. | Scope marks on most routes |
| [Outbound webhook](domains/notifications-and-events.md) | The client, the signature, and the address policy exist. | A provider, a config section, and a settings form. No code calls the client. |
| [Storage health](domains/system.md) | Status shows the state of library files. | A scheduled check for missing files, and repairs |

The working tree holds unfinished import work: a limit of 5 automatic retries for a file without a match, and correct file names for titles with a dot.

## Themes

The 240 items form 14 themes. Each item belongs to exactly one theme. The order of the themes is not a priority.

| ID | Theme | Outcome | Member items | Dependencies | Owner decisions |
|---|---|---|---|---|---|
| FUT-ROAD-01 | Safe defaults, access, and secrets | An install has strict defaults, narrow access, and one rule for each stored secret. | [FUT-SEC-02](security.md#future-direction), [FUT-SEC-03](security.md#future-direction), [FUT-SEC-04](security.md#future-direction), [FUT-SEC-05](security.md#future-direction), [FUT-SEC-06](security.md#future-direction), [FUT-SEC-07](security.md#future-direction), [FUT-SEC-08](security.md#future-direction), [FUT-SEC-11](security.md#future-direction), [FUT-SEC-13](security.md#future-direction), [FUT-SEC-19](security.md#future-direction), [FUT-SEC-20](security.md#future-direction), [FUT-SEC-21](security.md#future-direction), [FUT-SEC-22](security.md#future-direction), [FUT-API-03](api.md#future-direction), [FUT-ARCH-04](architecture.md#future-direction), [FUT-AUTH-04](domains/auth.md#future-direction), [FUT-AUTH-06](domains/auth.md#future-direction), [FUT-AUTH-07](domains/auth.md#future-direction), [FUT-AUTH-08](domains/auth.md#future-direction), [FUT-AUTH-09](domains/auth.md#future-direction), [FUT-CFG-05](configuration.md#future-direction), [FUT-CFG-06](configuration.md#future-direction), [FUT-CFG-07](configuration.md#future-direction), [FUT-CFG-08](configuration.md#future-direction), [FUT-PROD-06](product.md#future-direction), [FUT-DL-13](domains/downloads.md#future-direction), [FUT-PLAY-03](domains/streaming-and-playback.md#future-direction), [FUT-DATA-09](data-model.md#future-direction) | None on other themes. | D-09, D-10, D-12, D-13, D-14, D-15, D-16, D-17, D-18, D-19 |
| FUT-ROAD-02 | API tokens and outside clients | A script or another program can do each task that its token scope names, and nothing else. | [FUT-API-01](api.md#future-direction), [FUT-API-02](api.md#future-direction), [FUT-API-04](api.md#future-direction), [FUT-AUTH-01](domains/auth.md#future-direction), [FUT-AUTH-02](domains/auth.md#future-direction), [FUT-AUTH-03](domains/auth.md#future-direction), [FUT-CFG-09](configuration.md#future-direction), [FUT-LIB-12](domains/library.md#future-direction), [FUT-PLAY-05](domains/streaming-and-playback.md#future-direction), [FUT-PROD-09](product.md#future-direction), [FUT-SEC-09](security.md#future-direction), [FUT-SEC-17](security.md#future-direction), [FUT-SUB-02](domains/subtitles.md#future-direction), [FUT-SUB-03](domains/subtitles.md#future-direction), [FUT-SUB-04](domains/subtitles.md#future-direction), [FUT-SYS-06](domains/system.md#future-direction) | None on other themes. | D-20, D-21, D-22 |
| FUT-ROAD-03 | Safe jobs and imports across processes | A crash, a restart, or a second process never leaves an import, a scan, or a schedule in a wrong state. | [FUT-IMP-01](domains/imports.md#future-direction), [FUT-IMP-02](domains/imports.md#future-direction), [FUT-IMP-03](domains/imports.md#future-direction), [FUT-IMP-04](domains/imports.md#future-direction), [FUT-IMP-07](domains/imports.md#future-direction), [FUT-IMP-09](domains/imports.md#future-direction), [FUT-IMP-10](domains/imports.md#future-direction), [FUT-JOB-01](background-jobs.md#future-direction), [FUT-JOB-02](background-jobs.md#future-direction), [FUT-JOB-03](background-jobs.md#future-direction), [FUT-JOB-04](background-jobs.md#future-direction), [FUT-JOB-05](background-jobs.md#future-direction), [FUT-JOB-06](background-jobs.md#future-direction), [FUT-JOB-07](background-jobs.md#future-direction), [FUT-DATA-06](data-model.md#future-direction), [FUT-DATA-10](data-model.md#future-direction), [FUT-ARCH-08](architecture.md#future-direction), [FUT-DL-16](domains/downloads.md#future-direction), [FUT-SYS-07](domains/system.md#future-direction), [FUT-ENC-04](domains/encode.md#future-direction), [FUT-PRUNE-02](domains/prune.md#future-direction), [FUT-LIB-06](domains/library.md#future-direction) | None on other themes. | D-46, D-48, D-49, D-50, D-56, D-57 |
| FUT-ROAD-04 | Clear and recoverable downloads | The user always knows why a download was refused, stopped, or lost, and can recover it. | [FUT-DL-04](domains/downloads.md#future-direction), [FUT-DL-05](domains/downloads.md#future-direction), [FUT-DL-06](domains/downloads.md#future-direction), [FUT-DL-07](domains/downloads.md#future-direction), [FUT-DL-08](domains/downloads.md#future-direction), [FUT-DL-10](domains/downloads.md#future-direction), [FUT-DL-11](domains/downloads.md#future-direction), [FUT-DL-12](domains/downloads.md#future-direction), [FUT-DL-14](domains/downloads.md#future-direction), [FUT-DL-15](domains/downloads.md#future-direction), [FUT-LIB-05](domains/library.md#future-direction), [FUT-LIB-11](domains/library.md#future-direction), [FUT-API-05](api.md#future-direction), [FUT-API-06](api.md#future-direction), [FUT-FE-11](frontend.md#future-direction), [FUT-FE-18](frontend.md#future-direction), [FUT-SEC-16](security.md#future-direction), [FUT-PROD-11](product.md#future-direction) | None on other themes. | D-44, D-45, D-46, D-47 |
| FUT-ROAD-05 | Quality upgrades | The user can turn on better copies for movies and shows in the web app, without a loss of the old file. | [FUT-DL-01](domains/downloads.md#future-direction), [FUT-DL-02](domains/downloads.md#future-direction), [FUT-DL-03](domains/downloads.md#future-direction), [FUT-LIB-01](domains/library.md#future-direction), [FUT-LIB-02](domains/library.md#future-direction), [FUT-LIB-03](domains/library.md#future-direction), [FUT-CFG-02](configuration.md#future-direction), [FUT-FE-10](frontend.md#future-direction), [FUT-PROD-01](product.md#future-direction), [FUT-PROD-02](product.md#future-direction), [FUT-PROD-10](product.md#future-direction) | FUT-ROAD-04 for the active torrent rule (FUT-LIB-11). | D-03, D-05, D-08 |
| FUT-ROAD-06 | Release feed pilot | The operator can see if feeds would find releases earlier than the scheduled searches. | [FUT-FEED-01](domains/feeds.md#future-direction), [FUT-FEED-02](domains/feeds.md#future-direction), [FUT-FEED-03](domains/feeds.md#future-direction), [FUT-FEED-04](domains/feeds.md#future-direction), [FUT-FEED-05](domains/feeds.md#future-direction), [FUT-FEED-06](domains/feeds.md#future-direction), [FUT-FEED-07](domains/feeds.md#future-direction), [FUT-CFG-03](configuration.md#future-direction), [FUT-FE-09](frontend.md#future-direction), [FUT-PROD-03](product.md#future-direction) | FUT-ROAD-08 for the shared explanation report (FUT-DL-09). | D-01, D-08 |
| FUT-ROAD-07 | Viewing sync pilot | The operator can configure the comparison with a media server and inspect each result. | [FUT-VS-01](domains/viewing-sync.md#future-direction), [FUT-VS-02](domains/viewing-sync.md#future-direction), [FUT-VS-03](domains/viewing-sync.md#future-direction), [FUT-VS-04](domains/viewing-sync.md#future-direction), [FUT-VS-05](domains/viewing-sync.md#future-direction), [FUT-VS-06](domains/viewing-sync.md#future-direction), [FUT-VS-07](domains/viewing-sync.md#future-direction), [FUT-VS-08](domains/viewing-sync.md#future-direction), [FUT-CFG-04](configuration.md#future-direction), [FUT-FE-15](frontend.md#future-direction), [FUT-PROD-04](product.md#future-direction) | None on other themes. | D-02, D-06, D-07, D-08 |
| FUT-ROAD-08 | Search sources and metadata | A failing site, indexer, or provider removes only its own results, and the user can see why. | [FUT-IDX-01](domains/indexers.md#future-direction), [FUT-IDX-02](domains/indexers.md#future-direction), [FUT-IDX-03](domains/indexers.md#future-direction), [FUT-IDX-04](domains/indexers.md#future-direction), [FUT-IDX-07](domains/indexers.md#future-direction), [FUT-IDX-08](domains/indexers.md#future-direction), [FUT-IDX-09](domains/indexers.md#future-direction), [FUT-IDX-10](domains/indexers.md#future-direction), [FUT-IDX-11](domains/indexers.md#future-direction), [FUT-IDX-12](domains/indexers.md#future-direction), [FUT-IDX-13](domains/indexers.md#future-direction), [FUT-IDX-14](domains/indexers.md#future-direction), [FUT-IDX-15](domains/indexers.md#future-direction), [FUT-FE-08](frontend.md#future-direction), [FUT-DL-09](domains/downloads.md#future-direction), [FUT-META-02](domains/metadata.md#future-direction), [FUT-META-04](domains/metadata.md#future-direction), [FUT-META-05](domains/metadata.md#future-direction) | None on other themes. | D-51, D-52, D-53, D-54, D-55 |
| FUT-ROAD-09 | Notifications for each user and destination | Each user has an own inbox, gets the result of own requests, and the operator can send messages to a webhook. | [FUT-NOTIF-01](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-04](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-05](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-06](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-07](domains/notifications-and-events.md#future-direction), [FUT-RQ-02](domains/requests.md#future-direction), [FUT-CFG-10](configuration.md#future-direction), [FUT-DATA-02](data-model.md#future-direction), [FUT-FE-13](frontend.md#future-direction), [FUT-FE-14](frontend.md#future-direction), [FUT-PROD-05](product.md#future-direction), [FUT-SEC-01](security.md#future-direction), [FUT-SEC-14](security.md#future-direction), [FUT-SYS-05](domains/system.md#future-direction) | None on other themes. | D-28, D-29 |
| FUT-ROAD-10 | Discovery, collections, and personal views | Each user finds, saves, and follows titles in one place, on any device. | [FUT-FE-01](frontend.md#future-direction), [FUT-FE-02](frontend.md#future-direction), [FUT-FE-04](frontend.md#future-direction), [FUT-FE-12](frontend.md#future-direction), [FUT-FE-20](frontend.md#future-direction), [FUT-RQ-01](domains/requests.md#future-direction), [FUT-RQ-03](domains/requests.md#future-direction), [FUT-RQ-04](domains/requests.md#future-direction), [FUT-META-03](domains/metadata.md#future-direction), [FUT-LIB-04](domains/library.md#future-direction), [FUT-DATA-01](data-model.md#future-direction), [FUT-DATA-03](data-model.md#future-direction), [FUT-WL-01](domains/watchlists.md#future-direction), [FUT-WL-02](domains/watchlists.md#future-direction), [FUT-WL-04](domains/watchlists.md#future-direction), [FUT-API-08](api.md#future-direction), [FUT-SEC-15](security.md#future-direction), [FUT-PLAY-06](domains/streaming-and-playback.md#future-direction) | None on other themes. | D-11, D-24, D-25, D-26, D-27, D-30, D-31, D-32, D-34, D-60 |
| FUT-ROAD-11 | Playback and subtitles | Each library file can be downloaded, played, and read with the correct subtitles. | [FUT-PLAY-02](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-04](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-07](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-08](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-09](domains/streaming-and-playback.md#future-direction), [FUT-SUB-01](domains/subtitles.md#future-direction), [FUT-SUB-06](domains/subtitles.md#future-direction), [FUT-SUB-07](domains/subtitles.md#future-direction) | None on other themes. | D-33, D-59 |
| FUT-ROAD-12 | Library access for each user | The operator can limit which users see and play which titles. | [FUT-PLAY-01](domains/streaming-and-playback.md#future-direction), [FUT-LIB-13](domains/library.md#future-direction), [FUT-DATA-04](data-model.md#future-direction), [FUT-SEC-12](security.md#future-direction), [FUT-SUB-05](domains/subtitles.md#future-direction) | FUT-ROAD-02 for the shim access rules (FUT-SUB-02). | D-23 |
| FUT-ROAD-13 | Disk, storage health, and recovery | The operator can see, repair, reduce, and restore the library with a preview and a record of each change. | [FUT-SYS-01](domains/system.md#future-direction), [FUT-SYS-02](domains/system.md#future-direction), [FUT-SYS-03](domains/system.md#future-direction), [FUT-SYS-04](domains/system.md#future-direction), [FUT-FE-16](frontend.md#future-direction), [FUT-FE-17](frontend.md#future-direction), [FUT-ENC-01](domains/encode.md#future-direction), [FUT-ENC-02](domains/encode.md#future-direction), [FUT-ENC-03](domains/encode.md#future-direction), [FUT-ENC-05](domains/encode.md#future-direction), [FUT-PRUNE-01](domains/prune.md#future-direction), [FUT-PRUNE-03](domains/prune.md#future-direction), [FUT-ARCH-01](architecture.md#future-direction), [FUT-CFG-11](configuration.md#future-direction), [FUT-DATA-05](data-model.md#future-direction) | FUT-ROAD-03 for disk deadlines (FUT-JOB-02). | D-04, D-33, D-35, D-36, D-37, D-38, D-39, D-40, D-41, D-42, D-43 |
| FUT-ROAD-14 | Maintenance, speed, and release process | A change stays small, tested, and fast, and an operator can rebuild an install. | [FUT-API-07](api.md#future-direction), [FUT-API-09](api.md#future-direction), [FUT-ARCH-02](architecture.md#future-direction), [FUT-ARCH-03](architecture.md#future-direction), [FUT-ARCH-05](architecture.md#future-direction), [FUT-ARCH-06](architecture.md#future-direction), [FUT-ARCH-07](architecture.md#future-direction), [FUT-CFG-01](configuration.md#future-direction), [FUT-CFG-13](configuration.md#future-direction), [FUT-CFG-14](configuration.md#future-direction), [FUT-DATA-07](data-model.md#future-direction), [FUT-DATA-08](data-model.md#future-direction), [FUT-FE-03](frontend.md#future-direction), [FUT-FE-05](frontend.md#future-direction), [FUT-FE-06](frontend.md#future-direction), [FUT-FE-07](frontend.md#future-direction), [FUT-FE-19](frontend.md#future-direction), [FUT-IDX-05](domains/indexers.md#future-direction), [FUT-IDX-06](domains/indexers.md#future-direction), [FUT-IMP-05](domains/imports.md#future-direction), [FUT-IMP-06](domains/imports.md#future-direction), [FUT-IMP-08](domains/imports.md#future-direction), [FUT-LIB-07](domains/library.md#future-direction), [FUT-LIB-08](domains/library.md#future-direction), [FUT-LIB-09](domains/library.md#future-direction), [FUT-LIB-10](domains/library.md#future-direction), [FUT-META-01](domains/metadata.md#future-direction), [FUT-PROD-07](product.md#future-direction), [FUT-PROD-08](product.md#future-direction), [FUT-QA-01](quality-and-release.md#future-direction), [FUT-QA-02](quality-and-release.md#future-direction), [FUT-QA-03](quality-and-release.md#future-direction), [FUT-QA-04](quality-and-release.md#future-direction), [FUT-QA-05](quality-and-release.md#future-direction), [FUT-QA-06](quality-and-release.md#future-direction), [FUT-QA-07](quality-and-release.md#future-direction), [FUT-QA-08](quality-and-release.md#future-direction), [FUT-SEC-18](security.md#future-direction), [FUT-SYS-08](domains/system.md#future-direction), [FUT-WL-03](domains/watchlists.md#future-direction), [FUT-IDX-16](domains/indexers.md#future-direction), [FUT-SEC-10](security.md#future-direction), [FUT-AUTH-05](domains/auth.md#future-direction), [FUT-CFG-12](configuration.md#future-direction) | None on other themes. | D-39, D-50, D-58, D-60, D-61, D-62, D-63, D-64, D-65 |

### Safe defaults, access, and secrets

Theme FUT-ROAD-01. Owner decisions: D-09, D-10, D-12, D-13, D-14, D-15, D-16, D-17, D-18, D-19.

**Intent.** The default settings must protect the operator.

**Current state.** Sessions, roles, payload screening, and default-deny token scopes exist. The content security policy has an enforcement switch. See [security](security.md) and [auth](domains/auth.md).

**Designed target.**

- The content security policy blocks by default ([FUT-SEC-02](security.md#future-direction)). A later step uses hashes that match the static export and adds a report endpoint ([FUT-SEC-03](security.md#future-direction)).
- The code and the Docker example each set their own range of trusted proxies ([FUT-SEC-04](security.md#future-direction)).
- Connection tests and the webhook client share one set of address rules. Known self-hosted services can use LAN addresses ([FUT-SEC-05](security.md#future-direction)).
- One rule covers connection targets and stored credentials in all integrations ([FUT-SEC-19](security.md#future-direction)).
- Logs identify users by user ID ([FUT-SEC-06](security.md#future-direction)), and one redaction rule covers all log sources ([FUT-SEC-21](security.md#future-direction)).
- The docs site keeps the public copy of the API schema ([FUT-SEC-07](security.md#future-direction)).
- A first-visit page creates the first administrator, if the owner accepts it ([FUT-SEC-08](security.md#future-direction)).

**Constraints.** Archive extraction has fixed limits (REQ-PROD-030). A torrent release name with one of 12 executable file extensions as a separate word is refused (REQ-PROD-031). The content check refuses a torrent when it finds no meaningful video in the file list (REQ-PROD-032). The app never uses a placeholder token secret (REQ-PROD-033). A route that needs a user and has no scope mark returns 403 to a valid API token (REQ-PROD-080). With `[misc] csp_enabled` and `[misc] csp_enforce` on, the app enforces the content security policy (REQ-PROD-053).

**Dependency order.**

- [FUT-SEC-02](security.md#future-direction) comes before [FUT-SEC-03](security.md#future-direction). The hashes are a later, stricter step.
- [FUT-SEC-04](security.md#future-direction) needs the change of the Docker example in the same release.
- D-09 comes before [FUT-SEC-08](security.md#future-direction).
- [FUT-SEC-05](security.md#future-direction) needs the list of services that can use private addresses (D-17).

**Risks.**

- A stricter default can break an existing install at an upgrade. Release notes must name each change.
- Enforcement of the content security policy can block a part of the web app that no test opens.

### API tokens and outside clients

Theme FUT-ROAD-02. Owner decisions: D-20, D-21, D-22.

**Intent.** Automation gets narrow rights. The names of the scopes tell the truth.

**Current state.** Six scopes exist, and 20 route handlers accept a token. `library:read` opens only the movie list. `playback:write` and `settings:write` open nothing. The shim for Bazarr uses one shared key. See [auth](domains/auth.md), [API](api.md), and [subtitles](domains/subtitles.md).

**Designed target.**

- Each route that a scope name promises declares that scope: shows, movie details and changes, watchlists, requests, notifications, playback, settings, indexers, health details, logs, and updates ([FUT-API-01](api.md#future-direction)).
- Token creation, streams, and user administration accept a browser session only.
- A small command-line client covers health, search, download, and scan. It reads the token from a file descriptor, an environment variable, or the system keychain ([FUT-API-02](api.md#future-direction)).
- The read-only Sonarr and Radarr compatible routes accept a personal token with `library:read` in the `X-Api-Key` header only ([FUT-SUB-02](domains/subtitles.md#future-direction)). One more client follows after a user request and a compatibility test ([FUT-SUB-03](domains/subtitles.md#future-direction)).

**Constraints.** A route that needs a user and has no scope mark returns 403 to a valid API token (REQ-PROD-080). A scope never gives more than the role of its owner. The shim stays read-only.

**Dependency order.**

- The scope marks ([FUT-API-01](api.md#future-direction)) come before the command-line client ([FUT-API-02](api.md#future-direction)), because the client can only call routes that accept a token.
- [FUT-SUB-02](domains/subtitles.md#future-direction) comes before [FUT-SUB-03](domains/subtitles.md#future-direction), and [FUT-SUB-03](domains/subtitles.md#future-direction) comes before [FUT-SUB-04](domains/subtitles.md#future-direction). Design 568 sets this order.
- Until [FUT-API-01](api.md#future-direction) is complete, the docs and the token dialog must not promise more access than the code gives.

**Risks.**

- Each scope mark needs a test for the allowed and the refused scope.
- The library list of the shim needs a measurement with a second client.

### Safe jobs and imports across processes

Theme FUT-ROAD-03. Owner decisions: D-46, D-48, D-49, D-50, D-56, D-57.

**Intent.** The operator does not repair state by hand after a restart.

**Current state.** DBOS runs an interrupted job again from the start, for at most 3 recovery attempts. The scan lock exists in one process only. A scan row can stay at `running`. A queue rebuild can publish old data. Intervals above 24 hours run daily. The working tree holds the unfinished retry limit and the fix for titles with a dot. See [background jobs](background-jobs.md) and [imports](domains/imports.md).

**Designed target.**

- An operating system file lock covers scan imports and manual imports until the file work ends. File work finishes safely after a cancel. `scan_run` records its owner. Then a new worker can take over a stale scan ([FUT-IMP-01](domains/imports.md#future-direction)).
- A queue write that starts from an old read cannot replace newer data ([FUT-IMP-02](domains/imports.md#future-direction)).
- A schedule accepts real intervals above 24 hours ([FUT-JOB-04](background-jobs.md#future-direction)).
- One process owns the native torrent session ([FUT-ARCH-08](architecture.md#future-direction)).
- Disk calls on a dead mount have a deadline ([FUT-JOB-02](background-jobs.md#future-direction)).

**Constraints.** Each task is safe to repeat (REQ-PROD-090). Work that must finish after a cancel runs in an owned task (REQ-PROD-091). File deletes that a user starts do not follow this rule today. The import does not pick a file for an ambiguous movie. A person resolves it, or a later sweep imports it when the files are no longer ambiguous (REQ-PROD-070). An episode import has no such check.

**Dependency order.**

- The file lock comes first. Next comes file work that survives a cancel. Run ownership in `scan_run` follows, and the takeover rule is last. A database lease alone is not safe, because the old worker can still link files.
- [FUT-IMP-02](domains/imports.md#future-direction) needs a new protocol for slow reads. The investigation is blocked, so no build can start.
- [FUT-JOB-04](background-jobs.md#future-direction) also completes [FUT-IMP-09](domains/imports.md#future-direction), [FUT-DL-16](domains/downloads.md#future-direction), and [FUT-SYS-07](domains/system.md#future-direction), because they share one schedule function.
- [FUT-JOB-02](background-jobs.md#future-direction) also gives the rule for [FUT-ENC-04](domains/encode.md#future-direction) and [FUT-PRUNE-02](domains/prune.md#future-direction). A deadline must not release a title lock while a disk step can still change files.

**Risks.**

- A file lock can behave differently on a network file system, where many libraries are stored.
- A part of Design 636 predates DBOS. The owner must first decide how much of it is still necessary (D-48).

### Clear and recoverable downloads

Theme FUT-ROAD-04. Owner decisions: D-44, D-45, D-46, D-47.

**Intent.** A download ends in a library file or in a clear message.

**Current state.** Screening, blocks, retry, and the completion gate exist. A native move that always fails stays at 100 percent. An episode with a failed file row is never searched again. A Usenet result without a client gives an unclear error. See [downloads](domains/downloads.md).

**Designed target.**

- One service function changes a download to `finished` ([FUT-DL-15](domains/downloads.md#future-direction)).
- A move that always fails gives the status `error`, one notification, and a way to try again ([FUT-DL-08](domains/downloads.md#future-direction)).
- A Usenet result without a client returns 409 with a clear message, and the Download button is off ([FUT-DL-04](domains/downloads.md#future-direction)). A later slice adds upload of an `.nzb` file of up to 5 MiB ([FUT-DL-05](domains/downloads.md#future-direction)) and blocks for Usenet releases ([FUT-DL-06](domains/downloads.md#future-direction)).
- A superuser can confirm one download that the executable title check refuses. The content checks still apply, and the log records the override ([FUT-DL-07](domains/downloads.md#future-direction)).
- The server searches, sorts, and filters the torrent list with a matching total ([FUT-DL-10](domains/downloads.md#future-direction)).
- The open browser tab shows a message when screening removes a download ([FUT-DL-11](domains/downloads.md#future-direction)).

**Constraints.** A torrent release name with one of 12 executable file extensions as a separate word is refused (REQ-PROD-031). The content check refuses a torrent when it finds no meaningful video in the file list (REQ-PROD-032). Automatic download must never use the title override.

**Dependency order.**

- [FUT-DL-10](domains/downloads.md#future-direction) comes before [FUT-API-06](api.md#future-direction). The web app must stop its use of the full list before the server removes that response.
- [FUT-DL-04](domains/downloads.md#future-direction) comes before [FUT-DL-05](domains/downloads.md#future-direction) and [FUT-DL-06](domains/downloads.md#future-direction). Design 319 orders the slices this way.
- [FUT-DL-07](domains/downloads.md#future-direction) needs its error code in the API before the confirmation dialog in [FUT-FE-11](frontend.md#future-direction).
- [FUT-LIB-11](domains/library.md#future-direction) must be complete before quality upgrades work with `[misc] cleanup_after_import` off.

**Risks.**

- The title override must stay limited to one download and one superuser.
- A wrong rule for [FUT-DL-14](domains/downloads.md#future-direction) can download the same episode again and again.

### Quality upgrades

Theme FUT-ROAD-05. Owner decisions: D-03, D-05, D-08.

**Intent.** A poor first copy does not stay the only copy.

**Current state.** The pilot covers movies and compares resolution only. It is off by default. One key in `config.toml` turns it on. The two fields for each movie have no write path. Shows have no upgrade path. See [downloads](domains/downloads.md) and [library](domains/library.md).

**Designed target.**

- Settings get a global switch and a cutoff. Each movie gets its own controls ([FUT-DL-01](domains/downloads.md#future-direction)).
- Episodes get the same ladder and cutoff rules ([FUT-DL-02](domains/downloads.md#future-direction)).
- Codec and HDR values join the comparison ([FUT-DL-03](domains/downloads.md#future-direction)).

**Constraints.** An upgrade keeps the old file with the default file name template. Some custom templates give both files the same name, and the import then replaces the old file (REQ-PROD-060). The feature stays opt-in. A candidate must be strictly better and must not pass the cutoff.

**Dependency order.**

- [FUT-DL-01](domains/downloads.md#future-direction) needs an API for the two fields on a movie before the page controls.
- [FUT-DL-02](domains/downloads.md#future-direction) follows the movie rules, so D-05 must first say what a season pack can replace.
- [FUT-DL-03](domains/downloads.md#future-direction) needs a mapping from stored codec and HDR values to the quality order.

**Risks.**

- Each upgrade uses more disk space, because all files stay.
- A setup with `[misc] cleanup_after_import` off gets no upgrades until [FUT-LIB-11](domains/library.md#future-direction) is complete.

### Release feed pilot

Theme FUT-ROAD-06. Owner decisions: D-01, D-08.

**Intent.** Decisions about feeds use evidence.

**Current state.** The pilot is off by default. It polls Prowlarr, Jackett, and Torznab feeds and stores a decision for each release. It never downloads. The operator can read the decisions only in logs, metrics, or the database. See [feeds](domains/feeds.md).

**Designed target.**

- A read-only page shows the sources, their health, and each decision with its score and matched title ([FUT-FEED-01](domains/feeds.md#future-direction)).
- A metric compares each `would_grab` item with later downloads of the scheduled searches ([FUT-FEED-02](domains/feeds.md#future-direction)).
- Native sites with a JSON list and documented RSS feeds become sources that only observe ([FUT-FEED-03](domains/feeds.md#future-direction), [FUT-FEED-04](domains/feeds.md#future-direction)).
- A feed decision has the same report as Diagnose ([FUT-FEED-05](domains/feeds.md#future-direction)).

**Constraints.** Feeds record decisions and start no download (REQ-PROD-050). The code redacts the download URL of a feed item before it stores the item (REQ-PROD-083). The scheduled searches stay in all stages.

**Dependency order.**

- [FUT-FEED-06](domains/feeds.md#future-direction) comes before [FUT-FEED-02](domains/feeds.md#future-direction). An outage that turns off all Prowlarr sources would distort the measurement.
- [FUT-FEED-02](domains/feeds.md#future-direction) comes before D-01. Design 385 asks for proof before a download stage.

**Risks.**

- More sources add load on indexer sites.
- A page with the text `would_grab` can look like a promise to download. The page must say that nothing is downloaded.

### Viewing sync pilot

Theme FUT-ROAD-07. Owner decisions: D-02, D-06, D-07, D-08.

**Intent.** Watch data from Jellyfin can become useful in MiraMedia, but only after the matches are proven.

**Current state.** The pilot is off by default. It reads Jellyfin for mapped users and stores proposals and quarantined items. It writes no progress and no watched state. It has no route and no page. See [viewing sync](domains/viewing-sync.md).

**Designed target.**

- A settings form holds the server, the masked key, and the user map. Read-only lists show runs, proposals, and quarantined items ([FUT-VS-01](domains/viewing-sync.md#future-direction)).
- Episodes match through the provider IDs of the series ([FUT-VS-08](domains/viewing-sync.md#future-direction)).
- A second connector for Emby or Plex runs as a dry run ([FUT-VS-07](domains/viewing-sync.md#future-direction)).
- Design 386 describes later stages: progress writes ([FUT-VS-02](domains/viewing-sync.md#future-direction)), watched state writes ([FUT-VS-03](domains/viewing-sync.md#future-direction)), a Jellyfin webhook ([FUT-VS-04](domains/viewing-sync.md#future-direction)), a Trakt import ([FUT-VS-05](domains/viewing-sync.md#future-direction)), and two-way sync ([FUT-VS-06](domains/viewing-sync.md#future-direction)). No record shows an approval of these stages.

**Constraints.** Viewing sync reports proposals only (REQ-PROD-051). A manual watched state always wins. An unclear match never causes a write. State belongs to one user (REQ-PROD-082).

**Dependency order.**

- [FUT-VS-08](domains/viewing-sync.md#future-direction) comes before any judgment of the match results, because episode events use the wrong IDs today.
- [FUT-VS-01](domains/viewing-sync.md#future-direction) comes before D-02, so that the owner can inspect real proposals.
- Design 386 sets a gate before [FUT-VS-02](domains/viewing-sync.md#future-direction): at least 95 percent unique matches among items with a provider ID, fewer than 5 percent unmatched, and all mapped users found.
- [FUT-VS-06](domains/viewing-sync.md#future-direction) comes last. It needs a separate approval and a rule that stops a write loop.

**Risks.**

- After [FUT-VS-03](domains/viewing-sync.md#future-direction), a play in Jellyfin could make a title a prune candidate. The owner must accept this effect first.
- The Jellyfin webhook needs an authentication rule first (D-07).

### Search sources and metadata

Theme FUT-ROAD-08. Owner decisions: D-51, D-52, D-53, D-54, D-55.

**Intent.** Search results are complete, correctly scored, and explained.

**Current state.** The native indexer has mirror failover, and Diagnose explains a live search. One failed Prowlarr indexer removes all Prowlarr results. Unknown ages get the full recency bonus. TVDB errors stop the fallback. See [indexers](domains/indexers.md) and [metadata](domains/metadata.md).

**Designed target.**

- Three consecutive failures move a mirror to the end of the order for 300 seconds. No mirror is skipped ([FUT-IDX-01](domains/indexers.md#future-direction)). The mirror dialog marks failing mirrors ([FUT-IDX-02](domains/indexers.md#future-direction)).
- Other Prowlarr indexers keep their results when one fails ([FUT-IDX-12](domains/indexers.md#future-direction)).
- All parsers give `age` in days, and null for an unknown age ([FUT-IDX-11](domains/indexers.md#future-direction)).
- Diagnose can replay one release ([FUT-DL-09](domains/downloads.md#future-direction)) and can explain specials and custom queries ([FUT-IDX-08](domains/indexers.md#future-direction)).
- TVDB failures follow the same fallback as the other providers ([FUT-META-04](domains/metadata.md#future-direction)). A poster replaces the old file only after a successful decode ([FUT-META-05](domains/metadata.md#future-direction)).

**Constraints.** One failed source does not stop the others (REQ-PROD-022). Seeded mirrors are first-party domains (REQ-PROD-010). Diagnose starts no download (REQ-PROD-052).

**Dependency order.**

- [FUT-IDX-01](domains/indexers.md#future-direction) comes before [FUT-IDX-02](domains/indexers.md#future-direction) and [FUT-FE-08](frontend.md#future-direction). The dialog needs the health record.
- D-54 comes before [FUT-IDX-09](domains/indexers.md#future-direction), because the keys can be removed or connected.
- [FUT-IDX-11](domains/indexers.md#future-direction) changes scores. Do it before a comparison of feed decisions with search results.

**Risks.**

- The mirror health view shows the state of one process only. The page must say so.
- A score change can change which release the automatic download selects.

### Notifications for each user and destination

Theme FUT-ROAD-09. Owner decisions: D-28, D-29.

**Intent.** A message reaches the person who needs it.

**Current state.** The in-app inbox and four providers exist: email, Gotify, ntfy, and Pushover. The webhook client, its signature, and its address policy exist, but no provider calls them. Some messages never reach the inbox. See [notifications and events](domains/notifications-and-events.md).

**Designed target.**

- Each notification has an audience: everyone, superusers, or one user. A receipt stores the read and deleted state for each user ([FUT-NOTIF-02](domains/notifications-and-events.md#future-direction)).
- A requester gets a message when a request is approved, rejected, or fulfilled ([FUT-NOTIF-03](domains/notifications-and-events.md#future-direction)).
- Inbox changes arrive over the event stream with an unread count ([FUT-NOTIF-04](domains/notifications-and-events.md#future-direction)). A later slice adds mute rules for each category ([FUT-NOTIF-05](domains/notifications-and-events.md#future-direction)).
- The webhook becomes the fifth provider. It is off by default, and private networks need an explicit opt-in ([FUT-NOTIF-01](domains/notifications-and-events.md#future-direction)).

**Constraints.** External integrations are optional and off by default, with the update check as the exception (REQ-PROD-021). The request of another user looks absent (REQ-PROD-081). Watchlists and watch state belong to one user (REQ-PROD-082). External providers send each message once.

**Dependency order.**

- [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction) comes before [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-04](domains/notifications-and-events.md#future-direction), and [FUT-NOTIF-05](domains/notifications-and-events.md#future-direction). They need the audience and the receipt.
- [FUT-NOTIF-01](domains/notifications-and-events.md#future-direction) is independent of the inbox work. It needs a migration, because a table constraint fixes the provider names of the health rows.
- D-28 comes before the migration in [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction).

**Risks.**

- The migration has two steps and must keep the current read state.
- Webhook templates and custom headers are out of scope. A receiver must accept the fixed message format.

### Discovery, collections, and personal views

Theme FUT-ROAD-10. Owner decisions: D-11, D-24, D-25, D-26, D-27, D-30, D-31, D-32, D-34, D-60.

**Intent.** Discovery and personal organization do not feel like administration.

**Current state.** Discovery is split between two add pages and the dashboard rows. Lists are private and manual. Upcoming has a page but no calendar link. Library filters are lost on a reload. See [requests](domains/requests.md), [watchlists](domains/watchlists.md), and [frontend](frontend.md).

**Designed target.**

- One page at `/dashboard/discover` has a Shows tab, a Movies tab, and one search field. It offers the request and add actions ([FUT-RQ-01](domains/requests.md#future-direction)).
- A user saves a library filter as a smart collection. A collection has 1 to 32 rules that must all match. A user has at most 50 collections ([FUT-WL-01](domains/watchlists.md#future-direction)).
- A user creates a private calendar link with a secret that opens only that route. The user can rotate and revoke it ([FUT-WL-02](domains/watchlists.md#future-direction)).
- A user saves the filter, sort, and group of a list ([FUT-FE-04](frontend.md#future-direction)).

**Constraints.** Watchlists and watch state belong to one user (REQ-PROD-082). While requests are enabled, a regular user gets 403 from the direct add routes (REQ-PROD-006). Pages work on a phone, but some small controls are below 44 px today (REQ-PROD-105).

**Dependency order.**

- The first slice of the Discover page needs no backend change. Endless recommendations need [FUT-META-03](domains/metadata.md#future-direction) first, because the providers page differently.
- [FUT-DATA-01](data-model.md#future-direction) comes before the collection routes and pages. The rule validator comes before the evaluator.
- [FUT-DATA-03](data-model.md#future-direction) comes before [FUT-API-08](api.md#future-direction) and [FUT-FE-12](frontend.md#future-direction).

**Risks.**

- A calendar link is a personal credential. The guide must explain how to keep it and how to revoke it.
- Saved list views, smart collections, and watchlists can look alike. The names must keep them apart.

### Playback and subtitles

Theme FUT-ROAD-11. Owner decisions: D-33, D-59.

**Intent.** Playback works the same from each place in the app.

**Current state.** Direct play, the HLS cache, progress, and WebVTT conversion exist. The languages of a title have no effect on subtitles. The player shows no subtitles from Continue Watching, Watch Next, or a watchlist. See [streaming and playback](domains/streaming-and-playback.md) and [subtitles](domains/subtitles.md).

**Designed target.**

- Each download has a correct file name, also with characters outside Latin-1 ([FUT-PLAY-02](domains/streaming-and-playback.md#future-direction)).
- Subtitles work in every player entry point and after the browser remux fallback ([FUT-PLAY-08](domains/streaming-and-playback.md#future-direction)).
- One rule controls how many HLS encodes run ([FUT-PLAY-09](domains/streaming-and-playback.md#future-direction)).
- The languages of a title control status, search, and scan ([FUT-SUB-06](domains/subtitles.md#future-direction)). One parser reads all subtitle file names ([FUT-SUB-07](domains/subtitles.md#future-direction)).
- The vendored subtitle plugins match a reviewed upstream commit ([FUT-SUB-01](domains/subtitles.md#future-direction)).

**Constraints.** The product has a deployment profile for a NAS with about 2 GB of RAM (REQ-PROD-093). CI compares the vendored plugins with their upstream each week (REQ-PROD-014).

**Dependency order.**

- [FUT-SUB-07](domains/subtitles.md#future-direction) comes before [FUT-SUB-06](domains/subtitles.md#future-direction). A per-title language status is wrong while flags such as `sdh` are read as languages.
- [FUT-PLAY-07](domains/streaming-and-playback.md#future-direction) needs a stored file length.

**Risks.**

- Playback on a physical iOS device is not verified.
- A rule for encodes can make a second viewer wait.

### Library access for each user

Theme FUT-ROAD-12. Owner decisions: D-23.

**Intent.** A shared server can have titles that are not for everyone.

**Current state.** The library is shared by the household. The recorded plan asks for a design, and no design document exists. See [streaming and playback](domains/streaming-and-playback.md) and [security](security.md).

**Designed target.**

- None yet. The recorded intent is an optional rule behind a feature flag ([FUT-PLAY-01](domains/streaming-and-playback.md#future-direction)).
- The rule covers direct access by ID, HLS, subtitles, and downloads, with a test for each.

**Constraints.** The default stays a shared library, and existing users keep their access. The rule must not break the routes that Bazarr uses.

**Dependency order.**

- D-23 comes first, then the design document. No other step can start before them.
- The table ([FUT-DATA-04](data-model.md#future-direction)) comes before the shared check. The check comes before the routes for streams, library pages ([FUT-LIB-13](domains/library.md#future-direction)), and subtitles ([FUT-SUB-05](domains/subtitles.md#future-direction)).

**Risks.**

- The rule must cover each route. The route list of [FUT-SEC-22](security.md#future-direction) supports this.
- The design must also define search, watchlists, Upcoming, notifications, and requests.

### Disk, storage health, and recovery

Theme FUT-ROAD-13. Owner decisions: D-04, D-33, D-35, D-36, D-37, D-38, D-39, D-40, D-41, D-42, D-43.

**Intent.** Disk work is visible before it runs and explainable after it runs.

**Current state.** Status shows storage health and repairs nothing. The summary has no count of missing files. Encode and prune are off by default and have previews. An encode can repeat for the same file. No tested backup and restore guide exists. See [system](domains/system.md), [encode](domains/encode.md), and [prune](domains/prune.md).

**Designed target.**

- A scheduled check finds missing files and stores the result ([FUT-SYS-01](domains/system.md#future-direction)). One repair at a time follows, with a fresh check, a confirmation, and an audit record ([FUT-SYS-02](domains/system.md#future-direction)). Integrity rows then move from Imports to Status ([FUT-SYS-03](domains/system.md#future-direction)).
- A tested guide covers stop, dump, and restore to empty volumes. A report without secrets and a restore test support it. A revision mismatch stops the restore ([FUT-SYS-04](domains/system.md#future-direction)).
- An unchanged file with a finished attempt is not encoded again ([FUT-ENC-05](domains/encode.md#future-direction)). The preview names hard links and embedded subtitles ([FUT-ENC-01](domains/encode.md#future-direction)).
- The prune history gives the result of each selected title ([FUT-PRUNE-03](domains/prune.md#future-direction)).

**Constraints.** Prune and native encode delete or replace library files by rule. Both are off by default (REQ-PROD-040), and each has a preview that changes no library file (REQ-PROD-042). Prune deletes files only when `[prune] apply` is on, with at least one trigger and one rule (REQ-PROD-041). A manual delete, a library move, and an import are always available and have no such preview. An import replaces a file that has the same target name and a different size. The Status page shows an unknown value as unknown, but the Database tab shows some failed queries as zero (REQ-PROD-073). Prune reads local watch history only.

**Dependency order.**

- [FUT-SYS-01](domains/system.md#future-direction) comes before [FUT-SYS-02](domains/system.md#future-direction), and [FUT-SYS-02](domains/system.md#future-direction) comes before [FUT-SYS-03](domains/system.md#future-direction). Design 387 orders the slices this way.
- The guide and the restore test come before a recovery command (D-43).
- [FUT-PRUNE-01](domains/prune.md#future-direction) conflicts with the free-space trigger, because a holding area uses the same disk. D-36 must settle this first.
- [FUT-ENC-03](domains/encode.md#future-direction) needs a working second backend before the page shows a choice.

**Risks.**

- An unreadable library root must not turn all its files into missing files.
- Media files are not part of the backup. The guide must say this at the start.

### Maintenance, speed, and release process

Theme FUT-ROAD-14. Owner decisions: D-39, D-50, D-58, D-60, D-61, D-62, D-63, D-64, D-65.

**Intent.** The cost of each change stays low.

**Current state.** Tests, gates, generated clients, and version checks exist. Some modules are large, and the show and movie paths repeat code. Eight dependency pull requests are open. See [quality and release](quality-and-release.md), [architecture](architecture.md), and [data model](data-model.md).

**Designed target.**

- One pipeline imports a single file for shows and movies ([FUT-IMP-05](domains/imports.md#future-direction)). The show service, the Cloudflare solver, and the movie page become smaller modules ([FUT-LIB-08](domains/library.md#future-direction), [FUT-IDX-06](domains/indexers.md#future-direction), [FUT-FE-03](frontend.md#future-direction)).
- Services raise domain errors, and routers create HTTP errors ([FUT-API-07](api.md#future-direction)).
- The 404 handler works with a URL prefix and keeps the detail of a route ([FUT-ARCH-06](architecture.md#future-direction), [FUT-ARCH-07](architecture.md#future-direction)).
- Settings saves carry the revision of the browser tab ([FUT-CFG-14](configuration.md#future-direction)). The drift test covers all config sections ([FUT-CFG-01](configuration.md#future-direction)).
- One rule covers the names of all environment variables of the app ([FUT-CFG-12](configuration.md#future-direction)).
- Queries are measured on a large data set before an index is added ([FUT-DATA-07](data-model.md#future-direction)).

**Constraints.** The default tests need no database, and a separate CI job tests against PostgreSQL (REQ-PROD-100). A dependency has an active maintainer (REQ-PROD-013). One file owns the version (REQ-PROD-103).

**Dependency order.**

- Tests that pin the behavior come before each split or merge of modules.
- [FUT-DATA-07](data-model.md#future-direction) comes before [FUT-LIB-07](domains/library.md#future-direction), [FUT-META-01](domains/metadata.md#future-direction), and [FUT-DATA-08](data-model.md#future-direction). No measurement of their effect exists.
- [FUT-PROD-07](product.md#future-direction) and [FUT-QA-02](quality-and-release.md#future-direction) wait for `libtorrent` wheels above Python 3.13.
- [FUT-QA-04](quality-and-release.md#future-direction) needs a tag policy first (D-63).

**Risks.**

- A refactor without a behavior test can bring back an import defect.
- A database upgrade or a framework update can hide a behavior change. Review each major update alone.

## Design plans and their status

The status comes from a check of the code at the baseline. 16 designs are implemented, 12 are partly implemented, 11 are not started, and 2 are superseded. "n/a" means that the design has no number. The design documents are in `design/features/`. Git ignores them, except the ones that the project publishes. Mockups of the planned screens are in the design lab (`design/README.md`).

| Number | Title | Domain | Status | What remains | Future items |
|---|---|---|---|---|---|
| 238 | Playback progress | Playback | Implemented | None | None |
| 239 | Outbound webhook provider | Notifications | Partly implemented | Provider, config, settings form, health row, guide | [FUT-NOTIF-01](domains/notifications-and-events.md#future-direction), [FUT-CFG-10](configuration.md#future-direction), [FUT-FE-14](frontend.md#future-direction) |
| 272 | Upcoming list | Watchlists | Implemented | None | None |
| 309 | Quality upgrades | Downloads | Partly implemented | Settings and movie controls, shows, codec and HDR. Deletion of old files needs D-03. | [FUT-DL-01](domains/downloads.md#future-direction), [FUT-DL-02](domains/downloads.md#future-direction), [FUT-DL-03](domains/downloads.md#future-direction) |
| 310 | Up Next and watched state | Playback | Implemented | None. Three additions were deferred. | None. [FUT-PLAY-06](domains/streaming-and-playback.md#future-direction) holds the additions. |
| 311 | User-owned notifications | Notifications | Not started | Receipts, audiences, messages to requesters, migration | [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-04](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-05](domains/notifications-and-events.md#future-direction) |
| 312 | Discovery and request hub | Requests | Not started | Page, sidebar item, changed link | [FUT-RQ-01](domains/requests.md#future-direction), [FUT-FE-01](frontend.md#future-direction) |
| 313 | Smart collections | Library | Not started | Table, rules, routes, pages | [FUT-WL-01](domains/watchlists.md#future-direction), [FUT-LIB-04](domains/library.md#future-direction), [FUT-DATA-01](data-model.md#future-direction) |
| 319 | First-class Usenet acquisition | Downloads | Partly implemented | Clear errors, capability signal, `.nzb` upload, blocks | [FUT-DL-04](domains/downloads.md#future-direction), [FUT-DL-05](domains/downloads.md#future-direction), [FUT-DL-06](domains/downloads.md#future-direction) |
| 320 | Private calendar subscriptions | Watchlists | Not started | Tokens, calendar file, controls, and limits | [FUT-WL-02](domains/watchlists.md#future-direction), [FUT-API-08](api.md#future-direction), [FUT-DATA-03](data-model.md#future-direction), [FUT-FE-12](frontend.md#future-direction) |
| 321 | Disaster recovery workflow | System | Not started | Guide, recovery report, command templates, restore test | [FUT-SYS-04](domains/system.md#future-direction), [FUT-ARCH-01](architecture.md#future-direction), [FUT-DATA-05](data-model.md#future-direction) |
| 385 | Release-driven acquisition feeds | Feeds | Partly implemented | Accuracy metric, page, more sources. Downloads need D-01. | [FUT-FEED-01](domains/feeds.md#future-direction), [FUT-FEED-02](domains/feeds.md#future-direction), [FUT-FEED-03](domains/feeds.md#future-direction), [FUT-FEED-04](domains/feeds.md#future-direction) |
| 386 | External viewing-state sync | Viewing sync | Partly implemented | Settings and review page. All writes, the webhook, and Trakt need D-02. | [FUT-VS-01](domains/viewing-sync.md#future-direction), [FUT-VS-02](domains/viewing-sync.md#future-direction), [FUT-VS-03](domains/viewing-sync.md#future-direction), [FUT-VS-04](domains/viewing-sync.md#future-direction), [FUT-VS-05](domains/viewing-sync.md#future-direction), [FUT-VS-06](domains/viewing-sync.md#future-direction) |
| 387 | Storage health center | System | Partly implemented | Check for missing files, repairs, move of integrity rows | [FUT-SYS-01](domains/system.md#future-direction), [FUT-SYS-02](domains/system.md#future-direction), [FUT-SYS-03](domains/system.md#future-direction) |
| 388 | Scoped tokens and command line | Auth | Partly implemented | Scope marks on most routes, command-line client | [FUT-AUTH-01](domains/auth.md#future-direction), [FUT-AUTH-02](domains/auth.md#future-direction) |
| 513 | Library and stream access control | Playback | Not started | The design document, then the full build | [FUT-PLAY-01](domains/streaming-and-playback.md#future-direction), [FUT-LIB-13](domains/library.md#future-direction), [FUT-DATA-04](data-model.md#future-direction) |
| 520-568 | Execution workflow | Architecture | Implemented | None. It is a process record. | None |
| 536 | Title-gate override | Downloads | Not started | Request field, error code, audit log, confirmation | [FUT-DL-07](domains/downloads.md#future-direction), [FUT-FE-11](frontend.md#future-direction) |
| 541 | Native move-to-completed failure | Downloads | Not started | Detection, error state, one notification, a way to try again | [FUT-DL-08](domains/downloads.md#future-direction) |
| 553 | Per-mirror health and operator view | Indexers | Not started | Health record, order rule, route, mark in the dialog | [FUT-IDX-01](domains/indexers.md#future-direction), [FUT-IDX-02](domains/indexers.md#future-direction), [FUT-FE-08](frontend.md#future-direction) |
| 568 | Arr-compatible surface | Subtitles | Not started | Personal token, one more tested client | [FUT-SUB-02](domains/subtitles.md#future-direction), [FUT-SUB-03](domains/subtitles.md#future-direction), [FUT-SUB-04](domains/subtitles.md#future-direction) |
| 577 | Media-aware acquisition explanations | Indexers | Partly implemented | Replay of one release, explanation of feed decisions | [FUT-DL-09](domains/downloads.md#future-direction), [FUT-IDX-07](domains/indexers.md#future-direction), [FUT-FEED-05](domains/feeds.md#future-direction) |
| 578 | Read-only encode preflight | Encode | Partly implemented | Hard links, embedded subtitles, CSV export | [FUT-ENC-01](domains/encode.md#future-direction), [FUT-ENC-02](domains/encode.md#future-direction) |
| 579 | Offline Arr migration assessment | Imports | Superseded | None. The design decided not to build. | None. [FUT-IMP-08](domains/imports.md#future-direction) keeps the idea on record. |
| 623 | Live acquisition explanation surface | Indexers | Implemented | None | None |
| 624 | Shared encode preview surface | Encode | Implemented | None | None |
| 636 | Scan recovery safety | Imports | Not started | File lock, safe cancel, run ownership, takeover rule | [FUT-IMP-01](domains/imports.md#future-direction), [FUT-JOB-01](background-jobs.md#future-direction), [FUT-DATA-06](data-model.md#future-direction) |
| 643 | Scheduler worker health | System | Implemented | None | None |
| 644 | Preview decision details | Encode | Implemented | None | None |
| 662 | Bounded import search | Imports | Implemented | None | None |
| 663 | Preview comparison | Encode | Implemented | None | None |
| 664 | Notification delivery health | Notifications | Implemented | None | None |
| 671 | Notification delivery lifecycle | Notifications | Implemented | None | None |
| 691 | Bounded storage search | System | Implemented | None in the code. The cost limits for a very large library are open (D-42). | None |
| n/a | Eight-phase media import system | Imports | Implemented | None | None |
| n/a | Native indexer refactor with mirror failover | Indexers | Partly implemented | Site label. The circuit breaker, the class split, and a second site for one indexer can be dropped (D-51). | [FUT-IDX-03](domains/indexers.md#future-direction). [FUT-IDX-01](domains/indexers.md#future-direction) replaces the breaker. |
| n/a | Private watchlists and calendar navigation | Watchlists | Partly implemented | The alias `/dashboard/calendar` | [FUT-FE-20](frontend.md#future-direction) |
| n/a | Python to Node.js backend migration | Architecture | Superseded | None. The backend stays in Python. | None |
| n/a | Scalar API reference in the documentation | Frontend | Implemented | None. Generated pages were optional. | None. [FUT-FE-07](frontend.md#future-direction) holds the option. |
| n/a | SvelteKit to Next.js migration | Frontend | Implemented | None | None |
| n/a | Unified list design | Frontend | Partly implemented | Saved views, and virtual scrolling if a measurement shows a need | [FUT-FE-04](frontend.md#future-direction), [FUT-FE-05](frontend.md#future-direction) |

## Owner decision register

Each row needs an answer from the owner. The register makes no choice. The first four rows change an owner policy, so nobody can implement them as normal work. "New work" means that no future item in the specs contains the work today.

| ID | Decision | Why it is needed | Options | What each option unblocks | Specs |
|---|---|---|---|---|---|
| D-01 | Can a release feed start a download? | The policy is observe-only. Design 385 describes a download stage after proof: at least 7 days or 500 items, and 90 percent of the `would_grab` items downloaded later by a scheduled search. | A: stay observe-only. B: allow downloads after the proof. | A: [FUT-FEED-01](domains/feeds.md#future-direction) to [FUT-FEED-05](domains/feeds.md#future-direction) continue with no change of policy. B: a new download stage that no future item contains today. | [feeds](domains/feeds.md), [downloads](domains/downloads.md) |
| D-02 | Can viewing sync write watch data? | The policy is dry run only. A write to watched state can also change which titles prune selects. | A: stay dry run. B: write to MiraMedia only. C: also write to the media server. | A: [FUT-VS-01](domains/viewing-sync.md#future-direction), [FUT-VS-07](domains/viewing-sync.md#future-direction), and [FUT-VS-08](domains/viewing-sync.md#future-direction). B: [FUT-VS-02](domains/viewing-sync.md#future-direction) to [FUT-VS-05](domains/viewing-sync.md#future-direction). C: [FUT-VS-06](domains/viewing-sync.md#future-direction). | [viewing-sync](domains/viewing-sync.md), [streaming-and-playback](domains/streaming-and-playback.md), [prune](domains/prune.md) |
| D-03 | Can a quality upgrade delete the file that it replaces? | The policy keeps all files. With some custom file name templates, the code replaces the old file against the policy. Each upgrade therefore uses more disk space. | A: keep all files. B: add an opt-in deletion with a preview. | A: [FUT-DL-01](domains/downloads.md#future-direction) to [FUT-DL-03](domains/downloads.md#future-direction) continue. B: the last slice of Design 309, which no future item contains today. | [downloads](domains/downloads.md), [library](domains/library.md), [prune](domains/prune.md) |
| D-04 | Do encode and prune stay off by default? | Both features change or delete library files. | A: keep the opt-in defaults and the previews. B: turn one of them on for new installs. | A: no change is necessary. B: a new default, with a change of REQ-PROD-040. | [encode](domains/encode.md), [prune](domains/prune.md), [configuration](configuration.md) |
| D-05 | Which files can a season pack upgrade, and how do codec and HDR values compare? | A pack can hold a better copy for some episodes and a poorer copy for others. | For a pack. A: refuse it when one episode is already equal or better. B: accept it and keep all files. For values. A: resolution only. B: a fixed codec and HDR order. | The pack rule unblocks [FUT-DL-02](domains/downloads.md#future-direction). The value order unblocks [FUT-DL-03](domains/downloads.md#future-direction). | [downloads](domains/downloads.md), [library](domains/library.md) |
| D-06 | Which conflict rules apply to viewing sync writes? | The design and the code differ on completion. The other rules are recommendations only. | Decide four points. Does a manual watched state block progress import? Which file gets progress when a title has several? Must missing IMDb IDs be filled in first? Does Jellyfin or MiraMedia decide completion? | All four points unblock [FUT-VS-02](domains/viewing-sync.md#future-direction) and [FUT-VS-03](domains/viewing-sync.md#future-direction), if D-02 permits writes. | [viewing-sync](domains/viewing-sync.md) |
| D-07 | Which authentication does the viewing sync webhook use? | The webhook needs one recorded rule. | A: a header secret over TLS. B: the poll only. | A: [FUT-VS-04](domains/viewing-sync.md#future-direction). B: no webhook work. | [viewing-sync](domains/viewing-sync.md), [security](security.md) |
| D-08 | When does a pilot become a full feature with settings? | Quality upgrades, release feeds, and viewing sync need a file edit and a restart. | A: add settings while the feature is a pilot. B: add settings only after the owner accepts the feature. | A: [FUT-CFG-02](configuration.md#future-direction), [FUT-CFG-03](configuration.md#future-direction), and [FUT-CFG-04](configuration.md#future-direction) can start. B: [FUT-PROD-10](product.md#future-direction) decides for each pilot first. | [product](product.md), [configuration](configuration.md), [feeds](domains/feeds.md) |
| D-09 | Which flow creates the first administrator? | The new page needs a decision of the owner. | A: a first-visit page. B: another documented flow. | A: [FUT-SEC-08](security.md#future-direction) and [FUT-AUTH-04](domains/auth.md#future-direction). B: a guide. | [auth](domains/auth.md), [security](security.md), [product](product.md) |
| D-10 | Must the code defaults of the native parts match `config.example.toml`? | The promise that no external service is necessary depends on the example file. | A: turn the native parts on in the code. B: keep the code defaults off and state the condition. | A: the promise holds without the example file. B: a correction of the README only. | [product](product.md), [configuration](configuration.md) |
| D-11 | Which rule does the web app show for a direct add of a title? | While requests are enabled, a regular user gets 403 from the direct add routes. | A: hide the button from a regular user. B: show the button with an explanation. | Each option gives the Discover page ([FUT-RQ-01](domains/requests.md#future-direction)) one clear button rule. | [product](product.md), [requests](domains/requests.md), [auth](domains/auth.md) |
| D-12 | Which session controls does a self-hosted app need? | The account page needs one recorded set of controls. | A: keep the present set. B: define more controls. | B: new work that no future item contains today. | [security](security.md), [auth](domains/auth.md) |
| D-13 | Which rules apply to the number of superusers? | The user service and the group sync need one recorded rule. | A: add a rule to the user service. B: describe the recovery in a guide. | A: new work in the user service. B: a guide only. | [auth](domains/auth.md) |
| D-14 | How does the app behave with an unreachable identity provider, and can a user link an identity? | An unreachable provider stops the start of the API and each settings save. No page links a provider identity to an existing account. | For the start. A: start with password login only. B: stop. For the link. A: add an account page. B: keep one account for each path. | The first point unblocks a part of [FUT-AUTH-09](domains/auth.md#future-direction). The second point has no future item today. | [auth](domains/auth.md) |
| D-15 | Does the product get a second login factor and a session list? | Both are recorded ideas without a design. An earlier plan dropped the session list. | A: design both. B: rely on the identity provider for the second factor. | A: [FUT-SEC-13](security.md#future-direction). B: the item closes. | [auth](domains/auth.md), [security](security.md) |
| D-16 | Which protection rules apply to stored values? | The security spec needs one recorded rule. | A: record the present rules. B: define new rules. | B: new work that no future item contains today. | [security](security.md), [auth](domains/auth.md) |
| D-17 | Which services need private address access in the address rules for connection tests? | Self-hosted services run on the LAN, so the address rules need a list. | A: a fixed list of known services. B: an explicit switch for each integration. | Both: [FUT-SEC-05](security.md#future-direction) and [FUT-CFG-07](configuration.md#future-direction). | [security](security.md), [configuration](configuration.md) |
| D-18 | Which container profile does the Synology compose file use? | The profile needs a test on a NAS. | A: test the default profile and use it. B: keep the present profile and state the reason. | A: one profile for all compose files. | [security](security.md), [architecture](architecture.md) |
| D-19 | How does a person report a vulnerability? | The project needs one documented path. | A: add a policy with a private channel. B: use public issues. | A: a reporter can contact the maintainer before a fix is public. | [security](security.md) |
| D-20 | Which scopes do streams, indexer search, and the title override need? | A stream scope needs a security review. Search uses the scope `downloads:write` today. The title override needs a rule for tokens. | For streams. A: session only. B: a read scope after the review. For search. A: keep one scope. B: a separate scope. For the override. A: no tokens. B: tokens of superusers. | The search choice unblocks a part of [FUT-API-01](api.md#future-direction). The override choice unblocks [FUT-DL-07](domains/downloads.md#future-direction). The stream choice has no future item today. | [auth](domains/auth.md), [api](api.md), [streaming-and-playback](domains/streaming-and-playback.md), [downloads](domains/downloads.md) |
| D-21 | Is `/api/v1` a stable contract for scripts, and which list shape is standard? | Token clients need stable routes. Lists use an array with a header or an object with `items`. | For the contract. A: stable for scripts. B: only for the web app of the same version. For lists. A: array with a header. B: object with `items`. | The contract choice sets the support promise of [FUT-API-02](api.md#future-direction). The list choice sets the shape of new lists. | [api](api.md) |
| D-22 | Which client follows Bazarr on the shim, and which switch turns the shim on? | The design names no client. The docs say that `[subtitles.bazarr] enabled` is necessary, but the shim needs only its key. | Name one client after a user request. Then measure if an unpaged library list is acceptable. For the switch. A: obey `enabled`. B: correct the docs. | The client choice unblocks [FUT-SUB-03](domains/subtitles.md#future-direction) and [FUT-SUB-04](domains/subtitles.md#future-direction). | [subtitles](domains/subtitles.md) |
| D-23 | What is the rule for library access for each user? | The design needs these choices first. | For the unit. A: library. B: title. For the default with open registration. A: allow. B: deny. Also decide if a hidden title leaves search, watchlists, and requests. | All three choices unblock [FUT-PLAY-01](domains/streaming-and-playback.md#future-direction), [FUT-LIB-13](domains/library.md#future-direction), [FUT-DATA-04](data-model.md#future-direction), [FUT-SEC-12](security.md#future-direction), and [FUT-SUB-05](domains/subtitles.md#future-direction). | [streaming-and-playback](domains/streaming-and-playback.md), [library](domains/library.md), [security](security.md), [data-model](data-model.md) |
| D-24 | Which domain owns smart collections, and what follows the first version? | The rules work on library lists, but the watchlist hub is the natural place for the cards. | For the owner. A: library. B: watchlists. For later versions: quality rules, OR groups, sharing, or none of them. | The owner choice unblocks [FUT-WL-01](domains/watchlists.md#future-direction) and [FUT-DATA-01](data-model.md#future-direction). The other choice does not block the first version. | [watchlists](domains/watchlists.md), [library](domains/library.md), [data-model](data-model.md) |
| D-25 | Where are the controls for calendar links? | The links are personal credentials, but they belong to Upcoming. | A: Account settings. B: the Upcoming page. | Both: [FUT-FE-12](frontend.md#future-direction). | [watchlists](domains/watchlists.md), [frontend](frontend.md), [api](api.md) |
| D-26 | Is the old address `/dashboard/calendar` still wanted? | An early plan listed it. It does not exist. | A: add the alias. B: drop it. | A: [FUT-FE-20](frontend.md#future-direction). B: the private watchlists plan is complete. | [watchlists](domains/watchlists.md), [frontend](frontend.md) |
| D-27 | How does the Discover page relate to the add pages, and how do recommendations page? | The page repeats a part of the add pages. The providers do not page in the same way. | For the add pages. A: keep them. B: make them aliases. Also decide the first tab, the add button for users who can only request, and a combined search. For pages. A: show the first page only. B: complete [FUT-META-03](domains/metadata.md#future-direction) first. | The choices unblock [FUT-RQ-01](domains/requests.md#future-direction) and [FUT-FE-01](frontend.md#future-direction). Option B for pages unblocks endless recommendations. | [requests](domains/requests.md), [frontend](frontend.md), [metadata](domains/metadata.md) |
| D-28 | Who receives each notification? | The audience is fixed when a message is stored. | Decide four points. Does a background add failure go to the starter or to all superusers? Can one person get an email and an inbox message? Do inactive users get broadcasts? Who gets a message for a request without a MiraMedia user? | All four points unblock [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction) and [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction). | [notifications-and-events](domains/notifications-and-events.md), [requests](domains/requests.md), [data-model](data-model.md) |
| D-29 | What counts as a delivered notification, and is it tried again? | The health row shows only the last attempt. An email provider without recipients reports success. The Pushover adapter reads only the HTTP status. | Decide three points. Add a retry or a history, or neither. Treat no recipients as a failure or as a success. Read the JSON status of Pushover or not. | The points set the health rules of the new provider ([FUT-NOTIF-01](domains/notifications-and-events.md#future-direction)). | [notifications-and-events](domains/notifications-and-events.md) |
| D-30 | When is a show request complete? | One episode on disk marks a show or season request as `downloaded`. The owner kept this rule on purpose. | A: keep one episode. B: ask for all released episodes. | B: a message to the requester ([FUT-NOTIF-03](domains/notifications-and-events.md#future-direction)) then means a complete season. | [requests](domains/requests.md) |
| D-31 | Does `[requests.native] enabled = false` stop the fulfillment of Seerr requests? | The docs describe this key as the switch. The task runs when any backend is on. | A: the key stops all fulfillment. B: the task stays independent, and the docs change. | A: an operator can use Seerr without downloads from MiraMedia. B: a correction of the docs. | [requests](domains/requests.md) |
| D-32 | Does an add to a list also put a show in Watch Next? | The user guide says yes. The query uses only viewing activity. | A: change the query. B: change the guide. | A: a part of [FUT-PLAY-06](domains/streaming-and-playback.md#future-direction), which names shows that the user never started. B: a correction of the guide. | [watchlists](domains/watchlists.md), [streaming-and-playback](domains/streaming-and-playback.md) |
| D-33 | Is a title watched after its watched file is deleted? | The API says unwatched. Prune reads the stored row and sees watched. | A: keep the derived state. B: clear it with the file. | Both: one answer for the API and for prune. Without it, prune can select a new copy of the title. | [streaming-and-playback](domains/streaming-and-playback.md), [prune](domains/prune.md) |
| D-34 | Does an ended show keep an explicit continuous download override? | A refresh of an ended show removes the "on" value. Missing old episodes then get no search. | A: keep the value of the user. B: keep the present rule and state it in the guide. | A: old episodes of an ended show are searched again. | [library](domains/library.md), [downloads](domains/downloads.md) |
| D-35 | Which titles does prune protect, and in which order does it select? | A seeding torrent protects a title while its row exists. An inactive user can stop the watch rules. Expiry has no defined order. | For torrents. A: protect unfinished downloads only. B: also protect seeding. For users. A: count active users. B: count all users. For the order: name one, for example the oldest import first. | The order makes the preview and the run select the same titles. | [prune](domains/prune.md) |
| D-36 | Does prune get a recycle bin? | A deletion is final. A holding area uses the disk space that the free-space trigger wants to free. | A: no recycle bin. B: a holding area with a location, a retention time, and a rule for free space. | B: [FUT-PRUNE-01](domains/prune.md#future-direction). | [prune](domains/prune.md) |
| D-37 | How strict is the encode check? | A file without audio never matches an audio target. Verification can use facts from the file name when `ffprobe` fails. | For audio. A: no audio matches every target. B: keep the present rule. For verification. A: fail without a probe. B: keep the fallback. | The audio choice unblocks a part of [FUT-ENC-05](domains/encode.md#future-direction). Option A for verification closes a data-loss defect. | [encode](domains/encode.md) |
| D-38 | How does an operator clear an encode job that stays in `running`? | No route can clear the job after recovery cannot read its paths. | A: recovery marks it as failed. B: a new action clears it. | Both: the title can be queued again. | [encode](domains/encode.md) |
| D-39 | How long do history rows stay? | `encode_job`, `torrent_history`, `prune_run`, and `seerr_request_action` grow without a limit. | A: one retention rule for each table. B: keep all rows. | A: new maintenance work that no future item contains today. | [data-model](data-model.md), [encode](domains/encode.md), [prune](domains/prune.md), [requests](domains/requests.md) |
| D-40 | Are the extra file facts in the encode preview worth the extra reads? | Hard link and subtitle facts need more access to each file. | A: add both facts and the CSV export. B: add only the CSV export from stored facts. C: add nothing. | A: [FUT-ENC-01](domains/encode.md#future-direction) and [FUT-ENC-02](domains/encode.md#future-direction). B: [FUT-ENC-02](domains/encode.md#future-direction) and [FUT-FE-16](frontend.md#future-direction). | [encode](domains/encode.md) |
| D-41 | Does the encoder need a second backend? | The interface permits it, but no engine is chosen. | A: native only. B: name one engine. | B: [FUT-ENC-03](domains/encode.md#future-direction). | [encode](domains/encode.md) |
| D-42 | Which storage repairs come first, and what does Status store? | A repair changes files. A count of missing files needs a scheduled check. | Decide four points. A stored count or a list only. The first safe repairs. The time when integrity rows leave Imports. A cost limit for the storage search. | The first point unblocks [FUT-SYS-01](domains/system.md#future-direction). The second unblocks [FUT-SYS-02](domains/system.md#future-direction). The third unblocks [FUT-SYS-03](domains/system.md#future-direction). | [system](domains/system.md), [frontend](frontend.md) |
| D-43 | How far does disaster recovery go? | No tested backup guide exists. | For the tool. A: documented commands. B: a built-in command. For snapshots. A: leave them out. B: cover file system and volume snapshots. | Option A for both is sufficient to start [FUT-SYS-04](domains/system.md#future-direction), [FUT-ARCH-01](architecture.md#future-direction), and [FUT-DATA-05](data-model.md#future-direction). | [system](domains/system.md), [architecture](architecture.md), [data-model](data-model.md) |
| D-44 | Does the project build the title override? | A real title can look like an executable. The override is an exception from a check for one download. | A: build it for superusers. B: keep the refusal without an exception. | A: [FUT-DL-07](domains/downloads.md#future-direction), [FUT-FE-11](frontend.md#future-direction), and [FUT-SEC-16](security.md#future-direction). B: the three items close. | [downloads](domains/downloads.md), [security](security.md) |
| D-45 | Which file states permit a new automatic download of an episode? | An episode with any file row is skipped, also after a failed import or a lost file. | A: permit it for a missing file only. B: also permit it after a failed import. C: keep the manual recovery. | A and B: [FUT-DL-14](domains/downloads.md#future-direction) and [FUT-LIB-05](domains/library.md#future-direction). | [downloads](domains/downloads.md), [library](domains/library.md) |
| D-46 | How does the app recover a failed move? | A failed library move leaves linked files in the target. A native move that always fails gives no error. | For a library move. A: roll back. B: make a second try safe. For a native move. A: use the libtorrent alert. B: count failed attempts. | The first choice unblocks [FUT-LIB-06](domains/library.md#future-direction). The second unblocks [FUT-DL-08](domains/downloads.md#future-direction). | [library](domains/library.md), [downloads](domains/downloads.md) |
| D-47 | Which stable key identifies a Usenet release for a block? | A block needs a key that stays the same for one release. | A: a key from the indexer. B: the title with the size. C: no blocks for Usenet. | A and B: [FUT-DL-06](domains/downloads.md#future-direction). | [downloads](domains/downloads.md) |
| D-48 | How much of the scan recovery design is still necessary? | The design predates DBOS. DBOS runs an interrupted job again, but it does not lock files between processes. Many libraries are on network file systems. | A: the full design with a file lock. B: only a reset of a stale state. Test the lock on a network file system first. | A: [FUT-IMP-01](domains/imports.md#future-direction), [FUT-JOB-01](background-jobs.md#future-direction), and [FUT-DATA-06](data-model.md#future-direction). B: a part of [FUT-JOB-01](background-jobs.md#future-direction). | [imports](domains/imports.md), [background-jobs](background-jobs.md), [data-model](data-model.md) |
| D-49 | How do the Imports list and its retries behave? | The type filter and select-all cover one page of a search. An ambiguous movie is tried again although the result cannot change. | Decide three points. A search index after a measurement. A filter and a selection over all pages. A stop of the retry for ambiguous movies. | New work that no future item contains today. | [imports](domains/imports.md) |
| D-50 | Must an idea that an earlier review rejected be opened again? | An offline comparison with Sonarr or Radarr has no sample exports. A start signal from a download client lost to faster polling. | For each idea. A: keep it closed. B: ask for evidence of user demand. | B: [FUT-IMP-08](domains/imports.md#future-direction) and [FUT-IMP-07](domains/imports.md#future-direction). | [imports](domains/imports.md) |
| D-51 | Does mirror health replace the circuit breaker for each site? | Two plans solve the same problem. The breaker skips a mirror, and the newer design never does. | A: mirror health only. B: both. | A: [FUT-IDX-01](domains/indexers.md#future-direction) and [FUT-IDX-02](domains/indexers.md#future-direction), and the breaker is dropped. | [indexers](domains/indexers.md) |
| D-52 | What more must Diagnose explain? | The live report exists. The download dialog uses a live search stream that Diagnose does not explain. | For replay. A: build it. B: drop it. For the stream. A: explain it. B: keep it out of scope. | Replay unblocks [FUT-DL-09](domains/downloads.md#future-direction) and [FUT-IDX-07](domains/indexers.md#future-direction). The stream has no future item today. | [indexers](domains/indexers.md), [downloads](domains/downloads.md) |
| D-53 | Does the priority of a site change the order of equal results? | The priority changes only the start order of the searches. | A: use it for equal results. B: keep the start order and correct the text. | A: a change of the result order that no future item contains today. | [indexers](domains/indexers.md) |
| D-54 | Which configuration keys stay, and how does the app report a problem key? | Two native site keys have no effect. Legacy keys are converted on each read. Some keys need a restart without a message. An unknown key has no defined result. | Decide four points. Connect or remove the site keys. Set an end for the legacy conversion. Show "restart necessary" or not. Stop or warn for an unknown key. | The first point unblocks [FUT-IDX-09](domains/indexers.md#future-direction). The third unblocks a part of [FUT-CFG-13](configuration.md#future-direction). The other points are new work. | [configuration](configuration.md), [indexers](domains/indexers.md) |
| D-55 | Do `desired_languages` and `check_interval_hours` get the meaning that the docs give? | The first key filters nothing. The second key cannot make the weekly refresh run more often. | For each key. A: make it work. B: remove it or correct the docs. | New work that no future item contains today. | [metadata](domains/metadata.md), [configuration](configuration.md) |
| D-56 | Which time zone do cron times use, and does a second click join a waiting job? | Schedules use UTC, although `[misc] timezone` exists. | For time. A: UTC, stated in the guides. B: the configured zone. For the click. A: join the job. B: queue a new job. | The time choice is an input for [FUT-JOB-04](background-jobs.md#future-direction). The click has no future item today. | [background-jobs](background-jobs.md), [configuration](configuration.md) |
| D-57 | Which process owns the native torrent session? | Each API worker starts a session on the same port and resume folder. A dedicated scheduler can start one more. | A: the scheduler owner. B: one elected API worker. | Both: [FUT-ARCH-08](architecture.md#future-direction). | [architecture](architecture.md), [downloads](domains/downloads.md), [background-jobs](background-jobs.md) |
| D-58 | Which source describes the database? | Six indexes exist only in the migrations. `DATABASE_URL` changes the target of the migrations but not of the app. | For indexes. A: declare them in the ORM. B: filter them in `alembic/env.py`. For the address. A: the app reads the variable. B: the variable is removed or documented. | New work that no future item contains today. | [data-model](data-model.md) |
| D-59 | Does the table `subtitle_record` stay? | The app writes it and never reads it. | A: use it to show the source of a file. B: remove it. | New work that no future item contains today. | [subtitles](domains/subtitles.md), [data-model](data-model.md) |
| D-60 | Where do saved list views live, and what do long lists need? | The shared list design left these points open. | For views. A: the browser. B: the server. Also decide if a user can choose the row density. For long lists: measure server pages first. | The first choice unblocks [FUT-FE-04](frontend.md#future-direction). The measurement decides [FUT-FE-05](frontend.md#future-direction). | [frontend](frontend.md) |
| D-61 | How do pages handle a missing role and a login? | Some superuser pages show errors to a regular user. Login always opens the dashboard. | For the role. A: each page checks it. B: one clear message for 403. For login. A: return to the requested page. B: keep the dashboard. | New work that no future item contains today. | [frontend](frontend.md), [auth](domains/auth.md) |
| D-62 | Does the docs site get one page for each API endpoint? | The present reference is one interactive page. | A: add generated pages. B: keep one page. | A: [FUT-FE-07](frontend.md#future-direction). B: the item closes. | [frontend](frontend.md), [api](api.md) |
| D-63 | What must pass before a release, and how do compose files name images? | The release gates do not run the browser suites. The compose files need one rule for image names. | For gates. A: add the browser suites. B: rely on the CI result on `main`. For images. A: a release version. B: a digest. C: a variable of the operator. | The image choice unblocks [FUT-QA-04](quality-and-release.md#future-direction), [FUT-ARCH-03](architecture.md#future-direction), and [FUT-SEC-18](security.md#future-direction). | [quality-and-release](quality-and-release.md), [security](security.md), [architecture](architecture.md) |
| D-64 | Can superseded dependency pull requests close, and which Ruff group is first? | The working tree already has the target versions of five pull requests. | For pull requests 48, 47, 44, 43, and 39. A: close them. B: review them. For Ruff: broad exceptions first, or complexity first. | The first choice unblocks a part of [FUT-QA-01](quality-and-release.md#future-direction). The second unblocks [FUT-QA-05](quality-and-release.md#future-direction). | [quality-and-release](quality-and-release.md) |
| D-65 | Do the two owner policies get a public page? | The rules for first-party mirrors and maintained dependencies are visible only in their results. | A: publish both in the contributor docs. B: keep them internal. | A: a contributor can know the rule before a pull request. | [product](product.md), [indexers](domains/indexers.md) |

## Defect backlog

The specs record these defects in their "Known gaps" sections. The backlog has classes for the severity. One defect can occur in several specs, so class (b) merges the entries into one row. Classes (c) and (d) count the entries of each spec and do not merge them. A designed limit, internal debt, and a missing test are not in a class.

| Class | Content | Entries in the specs | Rows in this section |
|---|---|---|---|
| (b) | Data loss or wrong file operations | 64 | 53 |
| (c) | Wrong behavior that a user sees | 268 | 5 most important |
| (d) | Documentation that conflicts with the code | 114 | 4 most important |

Most entries come from a reading of the code. "Not verified" in the last column means that the writer of the spec put this label on the entry. An empty cell means that the entry has no such label. It does not mean that a person saw the defect in a running app.

### Class (a): security

This public set does not list security weaknesses that are not fixed. The maintainer keeps them in a private record.

### Class (b): data loss or wrong file operations

This class includes the loss of stored settings, state, and metadata.

| Defect | Known gaps | Label |
|---|---|---|
| **Imports.** A release with a loose video and a subtitle archive loses its video. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** A torrent import does not check the title. A wrong link gives a wrong import when the episode numbers match. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** The scan lock works in one process, so two processes can import from the same folder. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** An old queue result can replace a newer row and bring back a finished item. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** Empty quarantine folders stay on the disk. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** The route that clears the scan cache also deletes queued rows. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** A manual map creates a new row, and the failed row of the download stays. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** A scan import renames the source folder first. After a failed import, the hidden folder stays and no later scan finds it. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** A manual retry and a sweep can import the same torrent at the same time. | [imports](domains/imports.md#known-gaps) | Not verified |
| **Imports.** The result of a cancelled scan import during a file copy is unknown. | [imports](domains/imports.md#known-gaps) | Not verified |
| **Imports.** A library scan and a manual import can process the same folder at the same time. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** A failed rename is only logged, so the file row can name a file that does not exist. | [imports](domains/imports.md#known-gaps) |  |
| **Imports.** An import replaces a library file that has the same name and a different size, and gives no preview. | [product](product.md#known-gaps) |  |
| **Downloads.** A Usenet job stores its job ID as the source hash. A block can then use the wrong value. | [downloads](domains/downloads.md#known-gaps), [data-model](data-model.md#known-gaps) |  |
| **Downloads.** A delete can remove the row while the SABnzbd job still runs, or keep the row after a client error. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** A SABnzbd delete leaves the job in the client history. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** A `.torrent` file can stay in the completed folder. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** The startup cleanup deletes rows but leaves the jobs in the client. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** When the pause after an add fails, the job stays in the client and the row has no link. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** The daily cleanup can remove the empty folder of a known torrent when the root path has a symbolic link. | [downloads](domains/downloads.md#known-gaps) |  |
| **Downloads.** Each API worker starts a native torrent session on the same port and resume folder. | [architecture](architecture.md#known-gaps) |  |
| **Library.** Episode 10 also matches a file for episode 100. | [library](domains/library.md#known-gaps) |  |
| **Library.** A refresh or a new template can change the folder name. The server does not rename the old folder and can fail to find it. | [library](domains/library.md#known-gaps) |  |
| **Library.** A failed move leaves linked files in the target folder. | [library](domains/library.md#known-gaps) |  |
| **Library.** A movie row is deleted when the folder delete fails, so the files stay without a title. | [library](domains/library.md#known-gaps) |  |
| **Library.** User deletes, moves, imports, and refreshes do not take the media lock. They can overlap with prune or an encode. | [library](domains/library.md#known-gaps), [background-jobs](background-jobs.md#known-gaps) |  |
| **Library.** A cancelled delete can remove the files and keep the database rows. | [architecture](architecture.md#known-gaps), [product](product.md#known-gaps) |  |
| **Library.** With some custom file name templates, a quality upgrade gets the name of the old file and replaces it. | [library](domains/library.md#known-gaps), [product](product.md#known-gaps) |  |
| **Library.** A file delete with the wrong movie ID deletes the row of another movie and leaves its file. | [library](domains/library.md#known-gaps) |  |
| **Encode.** A file without audio is encoded again at each scan, with a new quality loss each time. | [encode](domains/encode.md#known-gaps) |  |
| **Encode.** The check of a new file can pass on facts from the file name when `ffprobe` fails. | [encode](domains/encode.md#known-gaps) |  |
| **Encode.** The check does not compare the new file with the target policy. | [encode](domains/encode.md#known-gaps) |  |
| **Encode.** An HDR file can be encoded without the HDR protection when `ffprobe` fails. | [encode](domains/encode.md#known-gaps) |  |
| **Encode.** Another video with the same name stem counts as a sidecar and can replace the new output. The original is then lost. | [encode](domains/encode.md#known-gaps) |  |
| **Encode.** After a failed restore or a crash during a restore, the original can exist only as a hidden backup that no code uses again. | [encode](domains/encode.md#known-gaps) |  |
| **Prune.** Two library folders on one disk count as two volumes, so a run with expiry on can delete more than the target needs. | [prune](domains/prune.md#known-gaps) |  |
| **Prune.** Expiry has no order. The preview and the run can select different titles. | [prune](domains/prune.md#known-gaps) |  |
| **Prune.** Two file rows with one path count two times. Prune can then delete a title without a gain of free space. | [prune](domains/prune.md#known-gaps) |  |
| **Prune.** The stored watched state stays after the file is deleted, so prune can see a new copy as watched. | [streaming-and-playback](domains/streaming-and-playback.md#known-gaps) |  |
| **Metadata.** A movie can get the stored name "Unknown" when the provider has no data. | [metadata](domains/metadata.md#known-gaps) |  |
| **Metadata.** A refresh that falls back from TMDB to TVDB, or the reverse, can store the data of a different title. | [metadata](domains/metadata.md#known-gaps) |  |
| **Metadata.** A failed poster download leaves a partial file or deletes the old poster. | [metadata](domains/metadata.md#known-gaps) |  |
| **Metadata.** A forced refresh through the IMDb fallback clears the stored rating. | [metadata](domains/metadata.md#known-gaps) |  |
| **Playback.** An old progress sample can arrive after a newer one and set a finished file back to incomplete. | [streaming-and-playback](domains/streaming-and-playback.md#known-gaps) |  |
| **API.** Two requests can write the same image variant at the same time, and a third can read a partial file. | [api](api.md#known-gaps) |  |
| **Settings.** An old browser tab can replace newer settings without a message. | [configuration](configuration.md#known-gaps), [product](product.md#known-gaps) |  |
| **Settings.** A log retention of 0 deletes all activity log rows at the next cleanup. An empty field sends 0. | [configuration](configuration.md#known-gaps), [system](domains/system.md#known-gaps) |  |
| **Settings.** Cancel in the import dialog merges the file into the settings. | [configuration](configuration.md#known-gaps), [frontend](frontend.md#known-gaps) |  |
| **Settings.** "Reset All" runs without a confirmation. | [frontend](frontend.md#known-gaps) |  |
| **Settings.** A server refresh can replace an unsaved draft. A link inside the app discards one without a warning. | [frontend](frontend.md#known-gaps) |  |
| **System.** The log handler drops a failed batch and reports nothing. | [system](domains/system.md#known-gaps) |  |
| **Requests.** After Seerr is on again, a pull replaces local changes, and deleted requests come back. | [requests](domains/requests.md#known-gaps) |  |
| **Requests.** When the provider of a request is not available, its number goes to another provider. The task can then add another title. | [requests](domains/requests.md#known-gaps) |  |

### Class (c): wrong behavior that a user sees

The rows below block a sign-in, a start, a file, or a complete source. An operator also counts as a user.

| Defect | Known gaps | Label |
|---|---|---|
| A password reset or invitation link loses its token and ends at the login page, so the user cannot set a password. | [auth](domains/auth.md#known-gaps) |  |
| The API does not start when the enabled identity provider is unreachable. | [auth](domains/auth.md#known-gaps) |  |
| The download of a file with a name outside Latin-1 fails with a server error. | [streaming-and-playback](domains/streaming-and-playback.md#known-gaps) |  |
| A library scan that stops in a crash can stay at "running", and the Scan button then refuses to start. | [imports](domains/imports.md#known-gaps), [background-jobs](background-jobs.md#known-gaps) |  |
| One failed Prowlarr indexer removes all Prowlarr results of a search. | [indexers](domains/indexers.md#known-gaps) |  |

### Class (d): documentation that conflicts with the code

The rows below can cause a wrong access, download, or deletion choice. The class also counts wrong text in the settings pages and in code comments.

| Conflict | Known gaps | Label |
|---|---|---|
| The authentication guide gives broad access to six token scopes. Only 20 route handlers accept a token. | [auth](domains/auth.md#known-gaps), [product](product.md#known-gaps), [api](api.md#known-gaps) |  |
| The requests guide describes `[requests.native]` as the fulfillment switch. With only Seerr on, MiraMedia still downloads. | [requests](domains/requests.md#known-gaps) |  |
| The settings card says that prune keeps the most recently imported episode. The code keeps the highest season and episode number. | [prune](domains/prune.md#known-gaps) |  |
| The show guide says that **Subtitle Languages** overrides the global list. The code ignores the value. | [subtitles](domains/subtitles.md#known-gaps) |  |

### Counts for classes (c) and (d)

| Spec | Class (c) | Class (d) |
|---|---|---|
| [product](product.md#known-gaps) | 4 | 9 |
| [architecture](architecture.md#known-gaps) | 3 | 6 |
| [data-model](data-model.md#known-gaps) | 4 | 3 |
| [background-jobs](background-jobs.md#known-gaps) | 7 | 2 |
| [api](api.md#known-gaps) | 5 | 3 |
| [configuration](configuration.md#known-gaps) | 23 | 8 |
| [security](security.md#known-gaps) | 3 | 0 |
| [frontend](frontend.md#known-gaps) | 33 | 7 |
| [quality-and-release](quality-and-release.md#known-gaps) | 0 | 5 |
| [library](domains/library.md#known-gaps) | 21 | 3 |
| [metadata](domains/metadata.md#known-gaps) | 11 | 3 |
| [indexers](domains/indexers.md#known-gaps) | 22 | 8 |
| [downloads](domains/downloads.md#known-gaps) | 21 | 4 |
| [feeds](domains/feeds.md#known-gaps) | 5 | 3 |
| [imports](domains/imports.md#known-gaps) | 10 | 8 |
| [streaming-and-playback](domains/streaming-and-playback.md#known-gaps) | 13 | 5 |
| [subtitles](domains/subtitles.md#known-gaps) | 11 | 6 |
| [encode](domains/encode.md#known-gaps) | 7 | 3 |
| [prune](domains/prune.md#known-gaps) | 4 | 3 |
| [watchlists](domains/watchlists.md#known-gaps) | 6 | 2 |
| [requests](domains/requests.md#known-gaps) | 11 | 4 |
| [viewing-sync](domains/viewing-sync.md#known-gaps) | 7 | 3 |
| [notifications-and-events](domains/notifications-and-events.md#known-gaps) | 8 | 4 |
| [auth](domains/auth.md#known-gaps) | 14 | 5 |
| [system](domains/system.md#known-gaps) | 15 | 7 |
| Total | 268 | 114 |

## Proposed horizons

This whole section is a proposal for the owner to confirm. It is not a commitment. It sets no date and no version. The criteria apply in this order:

1. **Now.** Hardening work and defects with a data-loss impact come first.
2. **Next.** Work that finishes a staged or partly built feature follows.
3. **Later.** New designed features follow after that.

The unfinished changes in the working tree are in "Now", because they fix imports and are already started. An item that needs an owner decision keeps its horizon when only a part of it waits. The dependency order in "Themes" also applies inside each horizon.

Each defect in class (b) belongs to "Now", also when no future item covers it. The owner can accept a gap as a limit and remove it.

### Now

Hardening work, defects with a data-loss impact, and the unfinished changes of the working tree.

| Work | Items |
|---|---|
| Finish the import changes in the working tree | [FUT-IMP-03](domains/imports.md#future-direction), [FUT-IMP-04](domains/imports.md#future-direction) |
| Safe defaults, access, and secrets | [FUT-SEC-06](security.md#future-direction), [FUT-AUTH-08](domains/auth.md#future-direction), [FUT-SEC-19](security.md#future-direction), [FUT-SEC-20](security.md#future-direction), [FUT-SEC-21](security.md#future-direction), [FUT-DL-13](domains/downloads.md#future-direction), [FUT-SEC-02](security.md#future-direction), [FUT-CFG-05](configuration.md#future-direction), [FUT-PROD-06](product.md#future-direction), [FUT-SEC-04](security.md#future-direction), [FUT-CFG-06](configuration.md#future-direction), [FUT-SEC-05](security.md#future-direction), [FUT-CFG-07](configuration.md#future-direction), [FUT-SEC-07](security.md#future-direction), [FUT-API-03](api.md#future-direction), [FUT-ARCH-04](architecture.md#future-direction), [FUT-PLAY-03](domains/streaming-and-playback.md#future-direction), [FUT-SEC-22](security.md#future-direction) |
| Reliable imports and downloads | [FUT-IMP-10](domains/imports.md#future-direction), [FUT-IMP-01](domains/imports.md#future-direction), [FUT-IMP-02](domains/imports.md#future-direction), [FUT-JOB-01](background-jobs.md#future-direction), [FUT-DATA-06](data-model.md#future-direction), [FUT-ARCH-08](architecture.md#future-direction), [FUT-LIB-06](domains/library.md#future-direction) |
| Prevent repeated encodes, lost posters, and lost settings | [FUT-ENC-05](domains/encode.md#future-direction), [FUT-META-05](domains/metadata.md#future-direction), [FUT-CFG-14](configuration.md#future-direction) |

### Next

Work that finishes a staged or partly built feature.

| Work | Items |
|---|---|
| Quality upgrades | [FUT-DL-01](domains/downloads.md#future-direction), [FUT-LIB-01](domains/library.md#future-direction), [FUT-CFG-02](configuration.md#future-direction), [FUT-FE-10](frontend.md#future-direction), [FUT-PROD-01](product.md#future-direction), [FUT-DL-02](domains/downloads.md#future-direction), [FUT-LIB-02](domains/library.md#future-direction), [FUT-PROD-02](product.md#future-direction), [FUT-DL-03](domains/downloads.md#future-direction), [FUT-LIB-03](domains/library.md#future-direction), [FUT-LIB-11](domains/library.md#future-direction) |
| Release feeds, observe only | [FUT-FEED-01](domains/feeds.md#future-direction), [FUT-FEED-02](domains/feeds.md#future-direction), [FUT-FEED-03](domains/feeds.md#future-direction), [FUT-FEED-04](domains/feeds.md#future-direction), [FUT-FEED-05](domains/feeds.md#future-direction), [FUT-FEED-06](domains/feeds.md#future-direction), [FUT-CFG-03](configuration.md#future-direction), [FUT-FE-09](frontend.md#future-direction), [FUT-PROD-03](product.md#future-direction) |
| Viewing sync, dry run only | [FUT-VS-01](domains/viewing-sync.md#future-direction), [FUT-VS-07](domains/viewing-sync.md#future-direction), [FUT-VS-08](domains/viewing-sync.md#future-direction), [FUT-CFG-04](configuration.md#future-direction), [FUT-FE-15](frontend.md#future-direction), [FUT-PROD-04](product.md#future-direction) |
| Token scopes and the command-line client | [FUT-API-01](api.md#future-direction), [FUT-AUTH-01](domains/auth.md#future-direction), [FUT-SEC-09](security.md#future-direction), [FUT-CFG-09](configuration.md#future-direction), [FUT-LIB-12](domains/library.md#future-direction), [FUT-PLAY-05](domains/streaming-and-playback.md#future-direction), [FUT-PROD-09](product.md#future-direction), [FUT-SYS-06](domains/system.md#future-direction), [FUT-API-02](api.md#future-direction), [FUT-AUTH-02](domains/auth.md#future-direction) |
| Webhook provider and screened download message | [FUT-NOTIF-01](domains/notifications-and-events.md#future-direction), [FUT-CFG-10](configuration.md#future-direction), [FUT-FE-14](frontend.md#future-direction), [FUT-PROD-05](product.md#future-direction), [FUT-SEC-14](security.md#future-direction), [FUT-NOTIF-06](domains/notifications-and-events.md#future-direction), [FUT-DL-11](domains/downloads.md#future-direction) |
| Storage health slices | [FUT-SYS-01](domains/system.md#future-direction), [FUT-SYS-02](domains/system.md#future-direction), [FUT-SYS-03](domains/system.md#future-direction), [FUT-FE-17](frontend.md#future-direction) |
| Encode preview facts | [FUT-ENC-01](domains/encode.md#future-direction), [FUT-ENC-02](domains/encode.md#future-direction), [FUT-FE-16](frontend.md#future-direction) |
| Usenet clarity | [FUT-DL-04](domains/downloads.md#future-direction), [FUT-DL-05](domains/downloads.md#future-direction), [FUT-DL-06](domains/downloads.md#future-direction), [FUT-FE-18](frontend.md#future-direction) |
| Diagnose replay and saved list views | [FUT-DL-09](domains/downloads.md#future-direction), [FUT-IDX-07](domains/indexers.md#future-direction), [FUT-FE-04](frontend.md#future-direction), [FUT-IDX-03](domains/indexers.md#future-direction) |
| Registration switch and script hashes | [FUT-SEC-11](security.md#future-direction), [FUT-AUTH-06](domains/auth.md#future-direction), [FUT-CFG-08](configuration.md#future-direction), [FUT-SEC-03](security.md#future-direction) |

### Later

New features that have a design and no code.

| Work | Items |
|---|---|
| Notifications for each user | [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction), [FUT-DATA-02](data-model.md#future-direction), [FUT-FE-13](frontend.md#future-direction), [FUT-SEC-01](security.md#future-direction) |
| Requester messages and live inbox | [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-04](domains/notifications-and-events.md#future-direction), [FUT-NOTIF-05](domains/notifications-and-events.md#future-direction), [FUT-RQ-02](domains/requests.md#future-direction) |
| Discover page | [FUT-RQ-01](domains/requests.md#future-direction), [FUT-FE-01](frontend.md#future-direction), [FUT-META-03](domains/metadata.md#future-direction) |
| Smart collections | [FUT-WL-01](domains/watchlists.md#future-direction), [FUT-LIB-04](domains/library.md#future-direction), [FUT-DATA-01](data-model.md#future-direction), [FUT-FE-02](frontend.md#future-direction) |
| Private calendar | [FUT-WL-02](domains/watchlists.md#future-direction), [FUT-API-08](api.md#future-direction), [FUT-DATA-03](data-model.md#future-direction), [FUT-FE-12](frontend.md#future-direction), [FUT-SEC-15](security.md#future-direction) |
| Mirror health | [FUT-IDX-01](domains/indexers.md#future-direction), [FUT-IDX-02](domains/indexers.md#future-direction), [FUT-FE-08](frontend.md#future-direction) |
| Title override and failed moves | [FUT-DL-07](domains/downloads.md#future-direction), [FUT-FE-11](frontend.md#future-direction), [FUT-SEC-16](security.md#future-direction), [FUT-DL-08](domains/downloads.md#future-direction) |
| Disaster recovery | [FUT-SYS-04](domains/system.md#future-direction), [FUT-ARCH-01](architecture.md#future-direction), [FUT-CFG-11](configuration.md#future-direction), [FUT-DATA-05](data-model.md#future-direction) |
| Personal token on the shim | [FUT-API-04](api.md#future-direction), [FUT-AUTH-03](domains/auth.md#future-direction), [FUT-SEC-17](security.md#future-direction), [FUT-SUB-02](domains/subtitles.md#future-direction), [FUT-SUB-03](domains/subtitles.md#future-direction), [FUT-SUB-04](domains/subtitles.md#future-direction) |

### Not placed: owner decision first

The item changes an owner policy, or its design cannot start without a decision.

| Work | Items |
|---|---|
| Writes from viewing sync (D-02) | [FUT-VS-02](domains/viewing-sync.md#future-direction), [FUT-VS-03](domains/viewing-sync.md#future-direction), [FUT-VS-04](domains/viewing-sync.md#future-direction), [FUT-VS-05](domains/viewing-sync.md#future-direction), [FUT-VS-06](domains/viewing-sync.md#future-direction) |
| First administrator (D-09) and second factor (D-15) | [FUT-SEC-08](security.md#future-direction), [FUT-AUTH-04](domains/auth.md#future-direction), [FUT-SEC-13](security.md#future-direction) |
| Library access rule (D-23) | [FUT-PLAY-01](domains/streaming-and-playback.md#future-direction), [FUT-LIB-13](domains/library.md#future-direction), [FUT-DATA-04](data-model.md#future-direction), [FUT-SEC-12](security.md#future-direction), [FUT-SUB-05](domains/subtitles.md#future-direction) |
| Recycle bin (D-36) and second encode backend (D-41) | [FUT-PRUNE-01](domains/prune.md#future-direction), [FUT-ENC-03](domains/encode.md#future-direction) |
| Pilots as full features (D-08) | [FUT-PROD-10](product.md#future-direction) |
| Ideas that an earlier review rejected (D-50) | [FUT-IMP-07](domains/imports.md#future-direction), [FUT-IMP-08](domains/imports.md#future-direction) |
| Calendar alias (D-26) | [FUT-FE-20](frontend.md#future-direction) |

### Not placed: no criterion applies

None of the criteria above selects these items. The owner can place each one.

| Theme | Items |
|---|---|
| Safe defaults, access, and secrets | [FUT-DATA-09](data-model.md#future-direction), [FUT-AUTH-07](domains/auth.md#future-direction), [FUT-AUTH-09](domains/auth.md#future-direction) |
| Safe jobs and imports across processes | [FUT-DATA-10](data-model.md#future-direction), [FUT-JOB-02](background-jobs.md#future-direction), [FUT-JOB-03](background-jobs.md#future-direction), [FUT-JOB-04](background-jobs.md#future-direction), [FUT-JOB-05](background-jobs.md#future-direction), [FUT-JOB-06](background-jobs.md#future-direction), [FUT-JOB-07](background-jobs.md#future-direction), [FUT-DL-16](domains/downloads.md#future-direction), [FUT-IMP-09](domains/imports.md#future-direction), [FUT-ENC-04](domains/encode.md#future-direction), [FUT-PRUNE-02](domains/prune.md#future-direction), [FUT-SYS-07](domains/system.md#future-direction) |
| Clear and recoverable downloads | [FUT-PROD-11](product.md#future-direction), [FUT-API-05](api.md#future-direction), [FUT-API-06](api.md#future-direction), [FUT-LIB-05](domains/library.md#future-direction), [FUT-DL-10](domains/downloads.md#future-direction), [FUT-DL-12](domains/downloads.md#future-direction), [FUT-DL-14](domains/downloads.md#future-direction), [FUT-DL-15](domains/downloads.md#future-direction) |
| Release feed pilot | [FUT-FEED-07](domains/feeds.md#future-direction) |
| Search sources and metadata | [FUT-META-02](domains/metadata.md#future-direction), [FUT-META-04](domains/metadata.md#future-direction), [FUT-IDX-04](domains/indexers.md#future-direction), [FUT-IDX-08](domains/indexers.md#future-direction), [FUT-IDX-09](domains/indexers.md#future-direction), [FUT-IDX-10](domains/indexers.md#future-direction), [FUT-IDX-11](domains/indexers.md#future-direction), [FUT-IDX-12](domains/indexers.md#future-direction), [FUT-IDX-13](domains/indexers.md#future-direction), [FUT-IDX-14](domains/indexers.md#future-direction), [FUT-IDX-15](domains/indexers.md#future-direction) |
| Notifications for each user and destination | [FUT-NOTIF-07](domains/notifications-and-events.md#future-direction), [FUT-SYS-05](domains/system.md#future-direction) |
| Discovery, collections, and personal views | [FUT-PLAY-06](domains/streaming-and-playback.md#future-direction), [FUT-WL-04](domains/watchlists.md#future-direction), [FUT-RQ-03](domains/requests.md#future-direction), [FUT-RQ-04](domains/requests.md#future-direction) |
| Playback and subtitles | [FUT-PLAY-02](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-04](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-07](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-08](domains/streaming-and-playback.md#future-direction), [FUT-PLAY-09](domains/streaming-and-playback.md#future-direction), [FUT-SUB-01](domains/subtitles.md#future-direction), [FUT-SUB-06](domains/subtitles.md#future-direction), [FUT-SUB-07](domains/subtitles.md#future-direction) |
| Disk, storage health, and recovery | [FUT-PRUNE-03](domains/prune.md#future-direction) |
| Maintenance, speed, and release process | [FUT-PROD-07](product.md#future-direction), [FUT-PROD-08](product.md#future-direction), [FUT-ARCH-02](architecture.md#future-direction), [FUT-ARCH-03](architecture.md#future-direction), [FUT-ARCH-05](architecture.md#future-direction), [FUT-ARCH-06](architecture.md#future-direction), [FUT-ARCH-07](architecture.md#future-direction), [FUT-DATA-07](data-model.md#future-direction), [FUT-DATA-08](data-model.md#future-direction), [FUT-API-07](api.md#future-direction), [FUT-API-09](api.md#future-direction), [FUT-CFG-01](configuration.md#future-direction), [FUT-CFG-12](configuration.md#future-direction), [FUT-CFG-13](configuration.md#future-direction), [FUT-SEC-10](security.md#future-direction), [FUT-SEC-18](security.md#future-direction), [FUT-FE-03](frontend.md#future-direction), [FUT-FE-05](frontend.md#future-direction), [FUT-FE-06](frontend.md#future-direction), [FUT-FE-07](frontend.md#future-direction), [FUT-FE-19](frontend.md#future-direction), [FUT-QA-01](quality-and-release.md#future-direction), [FUT-QA-02](quality-and-release.md#future-direction), [FUT-QA-03](quality-and-release.md#future-direction), [FUT-QA-04](quality-and-release.md#future-direction), [FUT-QA-05](quality-and-release.md#future-direction), [FUT-QA-06](quality-and-release.md#future-direction), [FUT-QA-07](quality-and-release.md#future-direction), [FUT-QA-08](quality-and-release.md#future-direction), [FUT-LIB-07](domains/library.md#future-direction), [FUT-LIB-08](domains/library.md#future-direction), [FUT-LIB-09](domains/library.md#future-direction), [FUT-LIB-10](domains/library.md#future-direction), [FUT-META-01](domains/metadata.md#future-direction), [FUT-IDX-05](domains/indexers.md#future-direction), [FUT-IDX-06](domains/indexers.md#future-direction), [FUT-IDX-16](domains/indexers.md#future-direction), [FUT-IMP-05](domains/imports.md#future-direction), [FUT-IMP-06](domains/imports.md#future-direction), [FUT-WL-03](domains/watchlists.md#future-direction), [FUT-AUTH-05](domains/auth.md#future-direction), [FUT-SYS-08](domains/system.md#future-direction) |

## Index of all future items

The tables list 240 items from 25 specs. The text is a short form. The linked spec has the full item. The last column gives the theme.

### product.md

Spec: [product](product.md#future-direction). Items: 11.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-PROD-01](product.md#future-direction) | Add settings and a control per movie for quality upgrades. Today the pilot has one global key. | Planned | FUT-ROAD-05 |
| [FUT-PROD-02](product.md#future-direction) | Add quality upgrades for shows. The retain-all rule for files continues to apply. | Planned | FUT-ROAD-05 |
| [FUT-PROD-03](product.md#future-direction) | Add a page to browse feed items and their recorded decisions. | Planned | FUT-ROAD-06 |
| [FUT-PROD-04](product.md#future-direction) | Support other media servers in viewing sync. The config is already neutral to the connector. | Candidate | FUT-ROAD-07 |
| [FUT-PROD-05](product.md#future-direction) | Add a webhook notification provider. The signed envelope, the destination policy, and the delivery client exist, and no provider calls them. | Planned | FUT-ROAD-09 |
| [FUT-PROD-06](product.md#future-direction) | Enforce the content security policy by default. | Planned | FUT-ROAD-01 |
| [FUT-PROD-07](product.md#future-direction) | Support a Python version above 3.13 when libtorrent wheels exist for it. | Candidate | FUT-ROAD-14 |
| [FUT-PROD-08](product.md#future-direction) | Reduce the validation cost of long show and movie lists. | Candidate | FUT-ROAD-14 |
| [FUT-PROD-09](product.md#future-direction) | Declare API token scopes on more routes, so that each scope has a use. | Planned | FUT-ROAD-02 |
| [FUT-PROD-10](product.md#future-direction) | Move a pilot to the Settings page when the owner accepts it as a full feature. | Proposal | FUT-ROAD-05 |
| [FUT-PROD-11](product.md#future-direction) | Extend the checks for fake releases and stuck imports. | Proposal | FUT-ROAD-04 |

### architecture.md

Spec: [architecture](architecture.md#future-direction). Items: 8.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-ARCH-01](architecture.md#future-direction) | Add a disaster recovery workflow: stop, dump, and restore to empty volumes, a recovery report without secrets, command templates, and a restore test on a disposable database. | Candidate | FUT-ROAD-13 |
| [FUT-ARCH-02](architecture.md#future-direction) | Support a Python version after 3.13 when libtorrent publishes wheels for it and CI tests it. | Candidate | FUT-ROAD-14 |
| [FUT-ARCH-03](architecture.md#future-direction) | Pin the image tags for reproducible installations. | Candidate | FUT-ROAD-14 |
| [FUT-ARCH-04](architecture.md#future-direction) | Require sign-in for `/openapi.json`. | Candidate | FUT-ROAD-01 |
| [FUT-ARCH-05](architecture.md#future-direction) | Move HTTP exceptions out of the services and into the router layer. | Candidate | FUT-ROAD-14 |
| [FUT-ARCH-06](architecture.md#future-direction) | Remove the URL prefix before the 404 handler and the trailing slash redirect compare paths, and add a test with a prefix. | Proposal | FUT-ROAD-14 |
| [FUT-ARCH-07](architecture.md#future-direction) | Keep the detail of a 404 that a route raises on purpose. | Proposal | FUT-ROAD-14 |
| [FUT-ARCH-08](architecture.md#future-direction) | Let only one process own the native torrent session. | Proposal | FUT-ROAD-03 |

### data-model.md

Spec: [data-model](data-model.md#future-direction). Items: 10.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-DATA-01](data-model.md#future-direction) | Add a table `smart_collection` for private saved library filters. | Candidate | FUT-ROAD-10 |
| [FUT-DATA-02](data-model.md#future-direction) | Add a table `notification_receipt` with the read and deleted state of each user. | Candidate | FUT-ROAD-09 |
| [FUT-DATA-03](data-model.md#future-direction) | Add a table `calendar_feed_tokens` for private calendar subscriptions. | Candidate | FUT-ROAD-10 |
| [FUT-DATA-04](data-model.md#future-direction) | Add an access table that limits which users can stream or download which titles. | Candidate | FUT-ROAD-12 |
| [FUT-DATA-05](data-model.md#future-direction) | Give operators a tested backup and restore guide. It covers a stop of the app, a database dump, a restore to empty volumes, and a check that the database revision matches the app. | Candidate | FUT-ROAD-13 |
| [FUT-DATA-06](data-model.md#future-direction) | Add run ownership to `scan_run`, for example a run token, so that a new worker can take over a scan that stopped. | Candidate | FUT-ROAD-03 |
| [FUT-DATA-07](data-model.md#future-direction) | Measure the library, Watch Next, and watchlist queries on a large data set. | Candidate | FUT-ROAD-14 |
| [FUT-DATA-08](data-model.md#future-direction) | Make the unique rule on `watchlist_item` (`watchlist_id`, `position`) deferrable. | Candidate | FUT-ROAD-14 |
| [FUT-DATA-09](data-model.md#future-direction) | Correct the deletion of a user with an external identity, and add a PostgreSQL test for the deletion of a user with rows in every user table. | Proposal | FUT-ROAD-01 |
| [FUT-DATA-10](data-model.md#future-direction) | Put all advisory lock keys in one module with one key for each purpose. | Proposal | FUT-ROAD-03 |

### background-jobs.md

Spec: [background-jobs](background-jobs.md#future-direction). Items: 7.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-JOB-01](background-jobs.md#future-direction) | Make library scans safe after a crash: a file lock around scan imports and manual resolves, file work that survives cancellation, an owner for each `scan_run` row, a takeover rule, and a way to clear a stuck state. | Candidate | FUT-ROAD-03 |
| [FUT-JOB-02](background-jobs.md#future-direction) | Add a deadline for owned disk work on a mount that does not answer. | Candidate | FUT-ROAD-03 |
| [FUT-JOB-03](background-jobs.md#future-direction) | Check the dedicated scheduler container against a live stack and record the result. | Candidate | FUT-ROAD-03 |
| [FUT-JOB-04](background-jobs.md#future-direction) | Support real intervals of more than 24 hours. | Proposal | FUT-ROAD-03 |
| [FUT-JOB-05](background-jobs.md#future-direction) | Let a standby API worker try again to become the leader. | Proposal | FUT-ROAD-03 |
| [FUT-JOB-06](background-jobs.md#future-direction) | Delete the records of jobs that reached the recovery limit. | Proposal | FUT-ROAD-03 |
| [FUT-JOB-07](background-jobs.md#future-direction) | Connect the database log handler in the dedicated scheduler. | Proposal | FUT-ROAD-03 |

### api.md

Spec: [api](api.md#future-direction). Items: 9.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-API-01](api.md#future-direction) | Declare token scopes on the routes that the scope names promise: shows, movie details and changes, watchlists, requests, notifications, playback, settings, indexers, health details, logs, and updates. | Planned | FUT-ROAD-02 |
| [FUT-API-02](api.md#future-direction) | Add a small command-line client for health, search, download, and scan. | Candidate | FUT-ROAD-02 |
| [FUT-API-03](api.md#future-direction) | Require a login for `/openapi.json` on an install. Keep the committed copy public on the docs site. | Candidate | FUT-ROAD-01 |
| [FUT-API-04](api.md#future-direction) | Accept a personal API token in the `X-Api-Key` header of the shim, only with `library:read`. | Candidate | FUT-ROAD-02 |
| [FUT-API-05](api.md#future-direction) | Add search, sort, and state filters to `/api/v1/torrents` with a matching total. | Candidate | FUT-ROAD-04 |
| [FUT-API-06](api.md#future-direction) | Remove the full torrent list for requests without `limit`. All callers must page first. | Candidate | FUT-ROAD-04 |
| [FUT-API-07](api.md#future-direction) | Move HTTP errors out of services and raise domain errors. | Candidate | FUT-ROAD-14 |
| [FUT-API-08](api.md#future-direction) | Add a private calendar feed for upcoming titles. A separate secret opens only that route. | Candidate | FUT-ROAD-10 |
| [FUT-API-09](api.md#future-direction) | Return a JSON `detail` for each 404 on an API path. | Proposal | FUT-ROAD-14 |

### configuration.md

Spec: [configuration](configuration.md#future-direction). Items: 14.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-CFG-01](configuration.md#future-direction) | Extend the drift test to all sections of `config.example.toml`, so that a new key cannot be missing from the example file. | Candidate | FUT-ROAD-14 |
| [FUT-CFG-02](configuration.md#future-direction) | Add controls to the settings page for movie quality upgrades. | Planned | FUT-ROAD-05 |
| [FUT-CFG-03](configuration.md#future-direction) | Add controls and a list view for release feeds. | Planned | FUT-ROAD-06 |
| [FUT-CFG-04](configuration.md#future-direction) | Add a settings form and a read-only list for viewing sync, including the user map. | Planned | FUT-ROAD-07 |
| [FUT-CFG-05](configuration.md#future-direction) | Enforce the Content Security Policy by default. | Planned | FUT-ROAD-01 |
| [FUT-CFG-06](configuration.md#future-direction) | Trust only the local host as a proxy by default. Set the wider range in the Docker example. | Candidate | FUT-ROAD-01 |
| [FUT-CFG-07](configuration.md#future-direction) | Apply the address rules of webhooks to integration tests. Permit LAN addresses for the known self-hosted services. | Candidate | FUT-ROAD-01 |
| [FUT-CFG-08](configuration.md#future-direction) | Add a switch for open registration to the settings page. | Candidate | FUT-ROAD-01 |
| [FUT-CFG-09](configuration.md#future-direction) | Mark the settings routes with a token scope. The scope `settings:write` exists, but no route uses it. | Planned | FUT-ROAD-02 |
| [FUT-CFG-10](configuration.md#future-direction) | Add a configuration section for an outbound webhook provider, with a masked secret. | Planned | FUT-ROAD-09 |
| [FUT-CFG-11](configuration.md#future-direction) | Document and test the recovery of a full instance. The settings export contains overrides only. | Candidate | FUT-ROAD-13 |
| [FUT-CFG-12](configuration.md#future-direction) | Use one rule for the names of all environment variables of the app. | Proposal | FUT-ROAD-14 |
| [FUT-CFG-13](configuration.md#future-direction) | Make the keys that are read at import follow the overrides, or remove them from the editable sections. | Proposal | FUT-ROAD-14 |
| [FUT-CFG-14](configuration.md#future-direction) | Accept a revision from the client in an update, so that an old browser tab gets 409. | Proposal | FUT-ROAD-14 |

### security.md

Spec: [security](security.md#future-direction). Items: 22.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-SEC-01](security.md#future-direction) | Give each notification an audience and a state for each user. | Candidate | FUT-ROAD-09 |
| [FUT-SEC-02](security.md#future-direction) | Make CSP enforcement the default. | Planned | FUT-ROAD-01 |
| [FUT-SEC-03](security.md#future-direction) | Use script hashes that match the static export in the CSP, and add an endpoint for violation reports. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-04](security.md#future-direction) | Trust forwarded headers only from the local host by default, and set the wider range in the Docker example. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-05](security.md#future-direction) | Apply address rules to the Settings test buttons, and allow LAN addresses for known self-hosted services. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-06](security.md#future-direction) | Identify users in logs by user ID. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-07](security.md#future-direction) | Need a login for the live API schema, and keep a public copy on the documentation site. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-08](security.md#future-direction) | Add a first-visit page that creates the administrator account. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-09](security.md#future-direction) | Declare token scopes on the remaining routes, and add a command-line client that uses them. | Planned | FUT-ROAD-02 |
| [FUT-SEC-10](security.md#future-direction) | Improve the session cache. | Candidate | FUT-ROAD-14 |
| [FUT-SEC-11](security.md#future-direction) | Add a registration switch to the Settings page. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-12](security.md#future-direction) | Add an optional access limit for libraries and streams for each user. | Candidate | FUT-ROAD-12 |
| [FUT-SEC-13](security.md#future-direction) | Add a second login factor and a list of active sessions. | Candidate | FUT-ROAD-01 |
| [FUT-SEC-14](security.md#future-direction) | Connect the webhook client to a webhook notification provider. | Planned | FUT-ROAD-09 |
| [FUT-SEC-15](security.md#future-direction) | Add private calendar subscriptions with a separate token for each user. | Candidate | FUT-ROAD-10 |
| [FUT-SEC-16](security.md#future-direction) | Let a superuser approve one release that the executable title check rejects. | Candidate | FUT-ROAD-04 |
| [FUT-SEC-17](security.md#future-direction) | Let other clients use the Bazarr shim with a scoped token. | Candidate | FUT-ROAD-02 |
| [FUT-SEC-18](security.md#future-direction) | Define a tag policy for the images in the compose files. | Candidate | FUT-ROAD-14 |
| [FUT-SEC-19](security.md#future-direction) | Use one rule for connection targets and stored credentials in all integrations. | Proposal | FUT-ROAD-01 |
| [FUT-SEC-20](security.md#future-direction) | Use one TLS policy for all mail server connections. | Proposal | FUT-ROAD-01 |
| [FUT-SEC-21](security.md#future-direction) | Use one redaction rule for all log sources. | Proposal | FUT-ROAD-01 |
| [FUT-SEC-22](security.md#future-direction) | Add a test that compares all routes without an access dependency with a reviewed public list. | Proposal | FUT-ROAD-01 |

### frontend.md

Spec: [frontend](frontend.md#future-direction). Items: 20.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-FE-01](frontend.md#future-direction) | Discover page. One page at `/dashboard/discover` finds, requests, and adds titles. | Candidate | FUT-ROAD-10 |
| [FUT-FE-02](frontend.md#future-direction) | Smart collections. A user saves the current library filter as a private collection and opens it later. | Candidate | FUT-ROAD-10 |
| [FUT-FE-03](frontend.md#future-direction) | Split the movie detail page into one data hook and separate components, as on the show page. | Candidate | FUT-ROAD-14 |
| [FUT-FE-04](frontend.md#future-direction) | Saved list views. A user saves the filter, sort, and group of a list. | Planned | FUT-ROAD-10 |
| [FUT-FE-05](frontend.md#future-direction) | Virtual scrolling for long lists. Lists now use pages and `content-visibility`. | Candidate | FUT-ROAD-14 |
| [FUT-FE-06](frontend.md#future-direction) | Accessibility review. Check the focus and `aria-hidden` warnings that shared drawers caused in October 2026, then test the main flows with a screen reader. | Candidate | FUT-ROAD-14 |
| [FUT-FE-07](frontend.md#future-direction) | One generated docs page per API endpoint. The present reference is one interactive page. | Candidate | FUT-ROAD-14 |
| [FUT-FE-08](frontend.md#future-direction) | Mirror health in the mirror dialog. The dialog marks a failing mirror and shows its failure count. | Candidate | FUT-ROAD-08 |
| [FUT-FE-09](frontend.md#future-direction) | Operator view for release feeds. A superuser sees feed items and the decision for each one. | Planned | FUT-ROAD-06 |
| [FUT-FE-10](frontend.md#future-direction) | Quality upgrade controls. Settings get a toggle, and each movie gets its own controls. | Planned | FUT-ROAD-05 |
| [FUT-FE-11](frontend.md#future-direction) | Confirmation for a flagged release title. The API rejects a release name that looks like an executable. | Candidate | FUT-ROAD-04 |
| [FUT-FE-12](frontend.md#future-direction) | Private calendar subscriptions. A user creates, rotates, and revokes a calendar link for the upcoming list. | Candidate | FUT-ROAD-10 |
| [FUT-FE-13](frontend.md#future-direction) | Notifications per user. Each user gets a separate read and deleted state, live updates, and an unread count. | Candidate | FUT-ROAD-09 |
| [FUT-FE-14](frontend.md#future-direction) | Webhook settings form. The notifications tab gets a form with a hidden secret and a test action. | Planned | FUT-ROAD-09 |
| [FUT-FE-15](frontend.md#future-direction) | Review view for viewing sync. An operator sees proposed changes and quarantined items. | Planned | FUT-ROAD-07 |
| [FUT-FE-16](frontend.md#future-direction) | CSV export of the encode preflight result. Encode owns the content. | Planned | FUT-ROAD-13 |
| [FUT-FE-17](frontend.md#future-direction) | Storage repairs. The Storage tab in Status offers one repair at a time, with a fresh check, a confirmation, and an audit record. | Planned | FUT-ROAD-13 |
| [FUT-FE-18](frontend.md#future-direction) | Usenet controls. The Download button is disabled for a Usenet result when no client exists. | Planned | FUT-ROAD-04 |
| [FUT-FE-19](frontend.md#future-direction) | Frontend package update. One open pull request updates 11 npm packages, including TypeScript 7.1 and Next.js 16.5.3. | Candidate | FUT-ROAD-14 |
| [FUT-FE-20](frontend.md#future-direction) | Calendar alias. The old address `/dashboard/calendar` opens the Upcoming page. | Planned | FUT-ROAD-10 |

### quality-and-release.md

Spec: [quality-and-release](quality-and-release.md#future-direction). Items: 8.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-QA-01](quality-and-release.md#future-direction) | Review the eight open dependency update pull requests. | Candidate | FUT-ROAD-14 |
| [FUT-QA-02](quality-and-release.md#future-direction) | Support Python 3.14 when `libtorrent` publishes wheels for it. | Candidate | FUT-ROAD-14 |
| [FUT-QA-03](quality-and-release.md#future-direction) | Remove the timing risk from `tests/test_scheduler_container_recipe.py` and the HLS cancel tests in `tests/test_transcode.py`. | Candidate | FUT-ROAD-14 |
| [FUT-QA-04](quality-and-release.md#future-direction) | Replace `latest` tags in the compose files, so that an old installation can be built again with the same images. `docker-compose.yaml` and `docker-compose.synology.yaml` use `latest` for the application. | Candidate | FUT-ROAD-14 |
| [FUT-QA-05](quality-and-release.md#future-direction) | Turn on more Ruff groups, including broad exceptions (`BLE`) and complexity (`C90`). | Candidate | FUT-ROAD-14 |
| [FUT-QA-06](quality-and-release.md#future-direction) | Remove two ignored test warnings. Use signing keys of at least 32 bytes in the auth tests, and set cookies on the test client and not on each request. | Candidate | FUT-ROAD-14 |
| [FUT-QA-07](quality-and-release.md#future-direction) | Check in a running application the UI fixes that were tested only with mocked data. | Candidate | FUT-ROAD-14 |
| [FUT-QA-08](quality-and-release.md#future-direction) | Declare minimum permissions in every workflow and set a time limit for each job. | Proposal | FUT-ROAD-14 |

### library.md

Spec: [library](domains/library.md#future-direction). Items: 13.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-LIB-01](domains/library.md#future-direction) | Add settings, API fields, and page controls for movie quality upgrades. | Planned | FUT-ROAD-05 |
| [FUT-LIB-02](domains/library.md#future-direction) | Add quality upgrades for episodes. | Planned | FUT-ROAD-05 |
| [FUT-LIB-03](domains/library.md#future-direction) | Compare codec and HDR values in quality upgrades. | Candidate | FUT-ROAD-05 |
| [FUT-LIB-04](domains/library.md#future-direction) | Add smart collections. A user saves a filter of 1 to 32 rules, and all rules must match. | Candidate | FUT-ROAD-10 |
| [FUT-LIB-05](domains/library.md#future-direction) | Search again for episodes with failed file rows or missing files. | Candidate | FUT-ROAD-04 |
| [FUT-LIB-06](domains/library.md#future-direction) | Define the cleanup of the target directory after a failed move. | Candidate | FUT-ROAD-03 |
| [FUT-LIB-07](domains/library.md#future-direction) | Add an index for `last_metadata_check`. | Candidate | FUT-ROAD-14 |
| [FUT-LIB-08](domains/library.md#future-direction) | Split the show service into smaller modules. | Candidate | FUT-ROAD-14 |
| [FUT-LIB-09](domains/library.md#future-direction) | Use one import pipeline for shows and movies. | Candidate | FUT-ROAD-14 |
| [FUT-LIB-10](domains/library.md#future-direction) | Split the movie detail page into smaller components. | Candidate | FUT-ROAD-14 |
| [FUT-LIB-11](domains/library.md#future-direction) | Let the movie sweep ignore the torrent link of a file that is already imported. | Candidate | FUT-ROAD-04 |
| [FUT-LIB-12](domains/library.md#future-direction) | Accept API tokens on more library read routes. | Planned | FUT-ROAD-02 |
| [FUT-LIB-13](domains/library.md#future-direction) | Limit library access for each user. | Candidate | FUT-ROAD-12 |

### metadata.md

Spec: [metadata](domains/metadata.md#future-direction). Items: 5.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-META-01](domains/metadata.md#future-direction) | Add an index for `last_metadata_check` on shows and movies. The intent is faster selection of due rows in large libraries. | Candidate | FUT-ROAD-14 |
| [FUT-META-02](domains/metadata.md#future-direction) | Refresh stored titles from Seerr when a title is renamed at the provider. | Candidate | FUT-ROAD-08 |
| [FUT-META-03](domains/metadata.md#future-direction) | Page recommendations the same way for all providers. The discovery hub in Design 312 needs this. | Candidate | FUT-ROAD-10 |
| [FUT-META-04](domains/metadata.md#future-direction) | Make TVDB failures follow the same fallback and HTTP 503 rules as the other providers, and reuse one TVDB login. | Proposal | FUT-ROAD-08 |
| [FUT-META-05](domains/metadata.md#future-direction) | Write posters to a temporary file and replace the old file only after a successful decode. | Proposal | FUT-ROAD-08 |

### indexers.md

Spec: [indexers](domains/indexers.md#future-direction). Items: 16.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-IDX-01](domains/indexers.md#future-direction) | Record the health of each mirror in memory. Move a mirror to the end for 300 seconds after 3 consecutive failures, and never skip it. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-02](domains/indexers.md#future-direction) | Show failing mirrors in the mirror dialog, through a new read route. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-03](domains/indexers.md#future-direction) | Show the provider kind of a site as a label. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-04](domains/indexers.md#future-direction) | Use one HTTP client and one Cloudflare rule for the site test and the search. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-05](domains/indexers.md#future-direction) | Remove `miramedia/indexers/utils.py` and give the relevance helpers public names. | Candidate | FUT-ROAD-14 |
| [FUT-IDX-06](domains/indexers.md#future-direction) | Add tests for the browser solver, then divide `miramedia/cloudflare/bypass.py` into smaller modules. | Candidate | FUT-ROAD-14 |
| [FUT-IDX-07](domains/indexers.md#future-direction) | Replay the decision for one selected candidate. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-08](domains/indexers.md#future-direction) | Explain searches for specials and custom queries. | Candidate | FUT-ROAD-08 |
| [FUT-IDX-09](domains/indexers.md#future-direction) | Remove `disabled_sites` and `custom_torznab_sites`, or make them work. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-10](domains/indexers.md#future-direction) | Keep an "Any" result with a score of 0. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-11](domains/indexers.md#future-direction) | Use days for `age` in all parsers, and null for an unknown age. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-12](domains/indexers.md#future-direction) | Keep the results of the other Prowlarr indexers when one indexer fails. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-13](domains/indexers.md#future-direction) | Correct the Jackett capability checks. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-14](domains/indexers.md#future-direction) | Apply indexer and Cloudflare settings changes without a restart. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-15](domains/indexers.md#future-direction) | Make the name and the class flags of a native site read-only in the API and the page. | Proposal | FUT-ROAD-08 |
| [FUT-IDX-16](domains/indexers.md#future-direction) | Put the origin rule for mirrors in one shared helper. | Proposal | FUT-ROAD-14 |

### downloads.md

Spec: [downloads](domains/downloads.md#future-direction). Items: 16.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-DL-01](domains/downloads.md#future-direction) | Controls for quality upgrades. Add a global switch and a cutoff in Settings. | Planned | FUT-ROAD-05 |
| [FUT-DL-02](domains/downloads.md#future-direction) | Quality upgrades for shows. An episode can get a better resolution. | Planned | FUT-ROAD-05 |
| [FUT-DL-03](domains/downloads.md#future-direction) | A codec and HDR ladder for upgrades, in addition to resolution. | Candidate | FUT-ROAD-05 |
| [FUT-DL-04](domains/downloads.md#future-direction) | Clear Usenet behavior without a client. The API returns 409 with a clear message when SABnzbd is off. | Planned | FUT-ROAD-04 |
| [FUT-DL-05](domains/downloads.md#future-direction) | Upload of an `.nzb` file of up to 5 MiB in the manual add. The file goes to SABnzbd. | Planned | FUT-ROAD-04 |
| [FUT-DL-06](domains/downloads.md#future-direction) | Blocks for Usenet releases. | Candidate | FUT-ROAD-04 |
| [FUT-DL-07](domains/downloads.md#future-direction) | An override for the executable title check. A superuser confirms it for one download. | Candidate | FUT-ROAD-04 |
| [FUT-DL-08](domains/downloads.md#future-direction) | Detection of a native move that always fails. The client reads the failure alert of libtorrent, or counts 5 failed attempts. | Candidate | FUT-ROAD-04 |
| [FUT-DL-09](domains/downloads.md#future-direction) | Replay of one chosen release in Diagnose. The same evaluator explains it. | Candidate | FUT-ROAD-08 |
| [FUT-DL-10](domains/downloads.md#future-direction) | Search, sort, and a status filter in the list API, with a matching total. | Candidate | FUT-ROAD-04 |
| [FUT-DL-11](domains/downloads.md#future-direction) | A message in the dashboard when screening removes a download. | Candidate | FUT-ROAD-04 |
| [FUT-DL-12](domains/downloads.md#future-direction) | File selection in the client. The client downloads only the necessary files of a release. | Candidate | FUT-ROAD-04 |
| [FUT-DL-13](domains/downloads.md#future-direction) | A request header for the SABnzbd key. This needs SABnzbd 3 or later. | Candidate | FUT-ROAD-01 |
| [FUT-DL-14](domains/downloads.md#future-direction) | A rule for the file states that allow a new automatic download of an episode, for example a failed import or a missing file. | Candidate | FUT-ROAD-04 |
| [FUT-DL-15](domains/downloads.md#future-direction) | Move the change to `finished` into one service function. | Proposal | FUT-ROAD-04 |
| [FUT-DL-16](domains/downloads.md#future-direction) | Real intervals above 23 hours for scheduled tasks, so that the audit runs weekly. | Proposal | FUT-ROAD-03 |

### feeds.md

Spec: [feeds](domains/feeds.md#future-direction). Items: 7.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-FEED-01](domains/feeds.md#future-direction) | A read-only view of the sources and the observations for a superuser. | Planned | FUT-ROAD-06 |
| [FUT-FEED-02](domains/feeds.md#future-direction) | A metric that compares each `would_grab` item with the later downloads of the scheduled searches. | Candidate | FUT-ROAD-06 |
| [FUT-FEED-03](domains/feeds.md#future-direction) | Latest lists of native sites that have a JSON API, as new feed sources. | Candidate | FUT-ROAD-06 |
| [FUT-FEED-04](domains/feeds.md#future-direction) | Documented RSS feeds as new sources. They only observe. | Candidate | FUT-ROAD-06 |
| [FUT-FEED-05](domains/feeds.md#future-direction) | An explanation of a feed decision with the same report as Diagnose. | Candidate | FUT-ROAD-06 |
| [FUT-FEED-06](domains/feeds.md#future-direction) | A failed read of the Prowlarr indexer list keeps the known sources enabled. | Candidate | FUT-ROAD-06 |
| [FUT-FEED-07](domains/feeds.md#future-direction) | Public names for the title functions that the bind step uses from the indexer module. | Candidate | FUT-ROAD-06 |

### imports.md

Spec: [imports](domains/imports.md#future-direction). Items: 10.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-IMP-01](domains/imports.md#future-direction) | Recover a library scan after its worker stops. An operating system file lock must cover scan imports and manual imports until the file work ends. | Candidate | FUT-ROAD-03 |
| [FUT-IMP-02](domains/imports.md#future-direction) | Order queue writes so that an old read cannot replace newer data. | Candidate | FUT-ROAD-03 |
| [FUT-IMP-03](domains/imports.md#future-direction) | Finish the retry change. A file without a match stops automatic retries after 5 attempts. | Planned | FUT-ROAD-03 |
| [FUT-IMP-04](domains/imports.md#future-direction) | Finish the file name change for titles with a dot, so that the name is not cut. | Planned | FUT-ROAD-03 |
| [FUT-IMP-05](domains/imports.md#future-direction) | Use one pipeline for the import of a single file. The episode and movie versions are separate today, so each fix needs two changes. | Candidate | FUT-ROAD-14 |
| [FUT-IMP-06](domains/imports.md#future-direction) | Move the rules of the resolve route into the service and use domain errors. | Candidate | FUT-ROAD-14 |
| [FUT-IMP-07](domains/imports.md#future-direction) | Start an import when a download client reports a finished download. | Candidate | FUT-ROAD-03 |
| [FUT-IMP-08](domains/imports.md#future-direction) | Compare a Sonarr or Radarr library with MiraMedia offline and show a report. | Candidate | FUT-ROAD-14 |
| [FUT-IMP-09](domains/imports.md#future-direction) | Schedule hour intervals above 23 correctly, so that the integrity audit can run weekly. | Proposal | FUT-ROAD-03 |
| [FUT-IMP-10](domains/imports.md#future-direction) | Keep loose files when a release also has an extracted archive, or limit the container rule to archives that contain a video. | Proposal | FUT-ROAD-03 |

### streaming-and-playback.md

Spec: [streaming-and-playback](domains/streaming-and-playback.md#future-direction). Items: 9.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-PLAY-01](domains/streaming-and-playback.md#future-direction) | Optional access control for streams and downloads. A rule limits which users can stream or download which titles. | Candidate | FUT-ROAD-12 |
| [FUT-PLAY-02](domains/streaming-and-playback.md#future-direction) | Safe download names. The header gets a cleaned ASCII name and an encoded UTF-8 name. | Candidate | FUT-ROAD-11 |
| [FUT-PLAY-03](domains/streaming-and-playback.md#future-direction) | Segment name check. The segment route accepts only names that ffmpeg writes (`seg_` with digits and `.ts`) and returns 404 for others. | Candidate | FUT-ROAD-01 |
| [FUT-PLAY-04](domains/streaming-and-playback.md#future-direction) | HLS file checks in a worker thread. The cache key must keep the path, the modification time, and the size. | Candidate | FUT-ROAD-11 |
| [FUT-PLAY-05](domains/streaming-and-playback.md#future-direction) | Open playback routes to tokens with the scope `playback:write`. Streams stay session only. | Planned | FUT-ROAD-02 |
| [FUT-PLAY-06](domains/streaming-and-playback.md#future-direction) | Watch Next additions that the design deferred: a percent-watched badge for each show, shows that the user never started, and absolute episode order for anime. | Candidate | FUT-ROAD-10 |
| [FUT-PLAY-07](domains/streaming-and-playback.md#future-direction) | A server check of the playback duration. The service compares the client value with the real file length before it sets the completed flag. | Candidate | FUT-ROAD-11 |
| [FUT-PLAY-08](domains/streaming-and-playback.md#future-direction) | Subtitles in every player entry point, and subtitle recovery after the fallback to the browser remux. | Proposal | FUT-ROAD-11 |
| [FUT-PLAY-09](domains/streaming-and-playback.md#future-direction) | A limit on concurrent HLS encodes. | Proposal | FUT-ROAD-11 |

### subtitles.md

Spec: [subtitles](domains/subtitles.md#future-direction). Items: 7.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-SUB-01](domains/subtitles.md#future-direction) | Update the six vendored plugins: `embeddedsubtitles`, `isubtitles`, `my_subs`, `subf2m`, `subtitlecat`, and `tvsubtitles`. | Candidate | FUT-ROAD-11 |
| [FUT-SUB-02](domains/subtitles.md#future-direction) | Accept a personal API token on the shim. The token must come only in the `X-Api-Key` header and must have the `library:read` scope. | Candidate | FUT-ROAD-02 |
| [FUT-SUB-03](domains/subtitles.md#future-direction) | Test and document one more read-only client for the shim. The work starts only after one user request and one compatibility report for a current client version. | Candidate | FUT-ROAD-02 |
| [FUT-SUB-04](domains/subtitles.md#future-direction) | Add the queue, wanted, and calendar endpoints to the shim when a tested client needs them. | Candidate | FUT-ROAD-02 |
| [FUT-SUB-05](domains/subtitles.md#future-direction) | Apply an optional access rule for library titles to the subtitle routes. | Candidate | FUT-ROAD-12 |
| [FUT-SUB-06](domains/subtitles.md#future-direction) | Use the per-title `subtitle_languages` value in status, search, and scan. | Proposal | FUT-ROAD-11 |
| [FUT-SUB-07](domains/subtitles.md#future-direction) | Use one parser for subtitle file names in the file list, the importer, and the stream routes. | Proposal | FUT-ROAD-11 |

### encode.md

Spec: [encode](domains/encode.md#future-direction). Items: 5.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-ENC-01](domains/encode.md#future-direction) | Add file facts to the preview. Detect hard links, so the user knows when a replacement does not free space. | Candidate | FUT-ROAD-13 |
| [FUT-ENC-02](domains/encode.md#future-direction) | Export a stored preview report as CSV. The export must use stored facts and must not contain file paths. | Planned | FUT-ROAD-13 |
| [FUT-ENC-03](domains/encode.md#future-direction) | Support a second encode backend. MiraMedia keeps the queue, policy, verification, and publication. | Candidate | FUT-ROAD-13 |
| [FUT-ENC-04](domains/encode.md#future-direction) | Set a deadline for disk calls on a dead network mount. Recovery must not release the title lock while a disk step can still change files. | Candidate | FUT-ROAD-03 |
| [FUT-ENC-05](domains/encode.md#future-direction) | Stop repeated encodes of the same unchanged file. Record the source identity and policy of a finished attempt, and skip the file until one of them changes. | Proposal | FUT-ROAD-13 |

### prune.md

Spec: [prune](domains/prune.md#future-direction). Items: 3.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-PRUNE-01](domains/prune.md#future-direction) | Add a recycle bin. A deleted title moves to a holding area and can be restored for a limited time. | Candidate | FUT-ROAD-13 |
| [FUT-PRUNE-02](domains/prune.md#future-direction) | Set a deadline for disk calls on a dead network mount. A run must not release the title lock while a deletion can still change files. | Candidate | FUT-ROAD-03 |
| [FUT-PRUNE-03](domains/prune.md#future-direction) | Record a result for each selected title: deleted, failed with a reason, or skipped because the title was busy. | Proposal | FUT-ROAD-13 |

### watchlists.md

Spec: [watchlists](domains/watchlists.md#future-direction). Items: 4.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-WL-01](domains/watchlists.md#future-direction) | Let a user save a library filter as a private smart collection. | Candidate | FUT-ROAD-10 |
| [FUT-WL-02](domains/watchlists.md#future-direction) | Let a user subscribe to Upcoming from a calendar app through a private link. | Candidate | FUT-ROAD-10 |
| [FUT-WL-03](domains/watchlists.md#future-direction) | Move the database commit out of the watchlist repository, so that one transaction covers watched state and removal. | Candidate | FUT-ROAD-14 |
| [FUT-WL-04](domains/watchlists.md#future-direction) | Add "Load more" to the Upcoming page, past the limit of 100 items. | Candidate | FUT-ROAD-10 |

### requests.md

Spec: [requests](domains/requests.md#future-direction). Items: 4.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-RQ-01](domains/requests.md#future-direction) | Add one Discover page to find, request, or add a title. | Candidate | FUT-ROAD-10 |
| [FUT-RQ-02](domains/requests.md#future-direction) | Tell the requester when a request is approved, rejected, or fulfilled. | Candidate | FUT-ROAD-09 |
| [FUT-RQ-03](domains/requests.md#future-direction) | Prevent two equal requests in Seerr when two processes send the same request. | Candidate | FUT-ROAD-10 |
| [FUT-RQ-04](domains/requests.md#future-direction) | Use the preferred quality of a request in the fulfillment, or remove the field. | Proposal | FUT-ROAD-10 |

### viewing-sync.md

Spec: [viewing-sync](domains/viewing-sync.md#future-direction). Items: 8.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-VS-01](domains/viewing-sync.md#future-direction) | Add a settings form and a read-only page for runs, proposals, and quarantined items. | Planned | FUT-ROAD-07 |
| [FUT-VS-02](domains/viewing-sync.md#future-direction) | Write playback progress from Jellyfin to MiraMedia. | Candidate | FUT-ROAD-07 |
| [FUT-VS-03](domains/viewing-sync.md#future-direction) | Write derived watched states from Jellyfin to MiraMedia. | Candidate | FUT-ROAD-07 |
| [FUT-VS-04](domains/viewing-sync.md#future-direction) | Receive changes from Jellyfin through a webhook, in addition to the poll. | Candidate | FUT-ROAD-07 |
| [FUT-VS-05](domains/viewing-sync.md#future-direction) | Import a watched history from Trakt. | Candidate | FUT-ROAD-07 |
| [FUT-VS-06](domains/viewing-sync.md#future-direction) | Synchronize progress in both directions. | Candidate | FUT-ROAD-07 |
| [FUT-VS-07](domains/viewing-sync.md#future-direction) | Add a second dry-run connector for Emby or Plex. | Candidate | FUT-ROAD-07 |
| [FUT-VS-08](domains/viewing-sync.md#future-direction) | Match episodes with the provider IDs of the series, not of the episode. | Proposal | FUT-ROAD-07 |

### notifications-and-events.md

Spec: [notifications-and-events](domains/notifications-and-events.md#future-direction). Items: 7.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-NOTIF-01](domains/notifications-and-events.md#future-direction) | Add the outbound webhook as a fifth provider, off by default. | Planned | FUT-ROAD-09 |
| [FUT-NOTIF-02](domains/notifications-and-events.md#future-direction) | Give each user a separate read and deleted state. A receipt table joins a notification to a user. | Candidate | FUT-ROAD-09 |
| [FUT-NOTIF-03](domains/notifications-and-events.md#future-direction) | Tell a requester when a request is approved, rejected, or fulfilled. | Candidate | FUT-ROAD-09 |
| [FUT-NOTIF-04](domains/notifications-and-events.md#future-direction) | Push inbox changes over the event stream and show an unread count for each user. | Candidate | FUT-ROAD-09 |
| [FUT-NOTIF-05](domains/notifications-and-events.md#future-direction) | Let a user mute notifications by category. | Candidate | FUT-ROAD-09 |
| [FUT-NOTIF-06](domains/notifications-and-events.md#future-direction) | Write an inbox row for a screened download and correct the page name in its message. | Candidate | FUT-ROAD-09 |
| [FUT-NOTIF-07](domains/notifications-and-events.md#future-direction) | Write an inbox row for a failed background add and for a new version. | Proposal | FUT-ROAD-09 |

### auth.md

Spec: [auth](domains/auth.md#future-direction). Items: 9.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-AUTH-01](domains/auth.md#future-direction) | Add scope marks to the routes that the six names promise. These are shows, movie details and changes, watchlists, requests, notifications, playback, settings, indexers, health details, logs, and updates. | Planned | FUT-ROAD-02 |
| [FUT-AUTH-02](domains/auth.md#future-direction) | Add a small command-line client for health, search, download, and scan. | Candidate | FUT-ROAD-02 |
| [FUT-AUTH-03](domains/auth.md#future-direction) | Accept a personal API token with `library:read` in the `X-Api-Key` header of the read-only Sonarr and Radarr compatible routes. | Candidate | FUT-ROAD-02 |
| [FUT-AUTH-04](domains/auth.md#future-direction) | Add a first-visit page that creates the first administrator. | Candidate | FUT-ROAD-01 |
| [FUT-AUTH-05](domains/auth.md#future-direction) | Improve the session cache. | Candidate | FUT-ROAD-14 |
| [FUT-AUTH-06](domains/auth.md#future-direction) | Add a switch for open registration to the settings page. The settings API already accepts the key. | Candidate | FUT-ROAD-01 |
| [FUT-AUTH-07](domains/auth.md#future-direction) | Remove the `admin_emails` startup code after a deprecation period. | Candidate | FUT-ROAD-01 |
| [FUT-AUTH-08](domains/auth.md#future-direction) | Identify a user in auth log messages by the user ID only. | Candidate | FUT-ROAD-01 |
| [FUT-AUTH-09](domains/auth.md#future-direction) | Fix the reset, approval, and provider redirect addresses, the delete of users with provider accounts, the startup with an unreachable provider, and the scope list of the login page. | Proposal | FUT-ROAD-01 |

### system.md

Spec: [system](domains/system.md#future-direction). Items: 8.

| ID | Item | Status | Theme |
|---|---|---|---|
| [FUT-SYS-01](domains/system.md#future-direction) | Find missing files with a scheduled check. The check stores its result, so the Status page can show a count and a check time without a disk walk in the request. | Planned | FUT-ROAD-13 |
| [FUT-SYS-02](domains/system.md#future-direction) | Repair one file at a time from the storage detail. Each repair checks the file again, asks for a confirmation, and writes an audit record. | Planned | FUT-ROAD-13 |
| [FUT-SYS-03](domains/system.md#future-direction) | Move the integrity rows from the Imports page to the Status page. | Planned | FUT-ROAD-13 |
| [FUT-SYS-04](domains/system.md#future-direction) | Document and test disaster recovery: stop, dump, and restore into empty volumes. | Candidate | FUT-ROAD-13 |
| [FUT-SYS-05](domains/system.md#future-direction) | Write delivery log records that identify the provider and the result. | Candidate | FUT-ROAD-09 |
| [FUT-SYS-06](domains/system.md#future-direction) | Let an API token with the `ops:read` scope read logs, update state, metrics, and health reports. | Planned | FUT-ROAD-02 |
| [FUT-SYS-07](domains/system.md#future-direction) | Honor check intervals above 24 hours. | Proposal | FUT-ROAD-03 |
| [FUT-SYS-08](domains/system.md#future-direction) | Show a failed update check as "not known", with the time of the last good check. | Proposal | FUT-ROAD-14 |

## Known gaps

### What this roadmap cannot state

- An effort or a cost for an item. No estimate exists in the sources.
- An order between themes, except the dependencies in the theme table.
- The approval of each Planned item. The specs give the status, and no separate approval record is in the repository.
- A state after 2026-12-24. The code, the plans, and the dependency pull requests were checked on that day only.

### Work that occurs under more than one ID

44 groups of related work occur under more than one ID, because each spec states the work from its own point of view. All IDs of one group have the same status value. The theme table in "Themes" shows the IDs of each group together.

### Items with an unclear state

The research could not confirm the state of these items from the code. A later manual check leaves no trace in the repository.

| Item | Why the state is unclear | Related items |
|---|---|---|
| Refresh of renamed Seerr titles | The absence comes from the text of a plan. | [FUT-META-02](domains/metadata.md#future-direction) |
| Playback on a real iOS device | No recorded test exists. | None |
| Two equal requests to Seerr at the same time | The race was found by reading and was not reproduced. | [FUT-RQ-03](domains/requests.md#future-direction) |
| An old sync cursor in the future | It depends on the data of each install. | None |
| The dedicated scheduler container against a live stack | The recorded check was blocked. | [FUT-JOB-03](background-jobs.md#future-direction) |
| The rule on watchlist positions | The current constraint was not read again. | [FUT-DATA-08](data-model.md#future-direction) |
| Focus and `aria-hidden` warnings of shared drawers | They were seen in October 2026 and not reproduced. | [FUT-FE-06](frontend.md#future-direction) |
| UI fixes that were tested with mocked data only | The check in a running app was blocked. | [FUT-QA-07](quality-and-release.md#future-direction) |

### Limits of the defect backlog

- The classes are a judgment of this roadmap. The specs do not set a severity.
- The defect text repeats the owner spec. This roadmap did not reproduce a defect in a running app.
- Some defects have no future item. "Now" includes them through the defect tables only.

## Future direction

The sections from "Themes" to "Index of all future items" are the future direction of the product. The theme IDs `FUT-ROAD-01` to `FUT-ROAD-14` identify the groups. The owner confirms the horizons and answers the decision register before a theme becomes planned work.
