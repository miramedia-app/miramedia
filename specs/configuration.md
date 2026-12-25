# Configuration

| | |
|---|---|
| Status | Shipped. |
| Code | `miramedia/config.py`, `miramedia/settings/`, `config.example.toml`, `.env.example`, `web/src/app/(dashboard)/dashboard/system/settings/` |
| API prefix | `/api/v1/system/settings` |
| Baseline | Version 1.2.0 |

## Purpose

MiraMedia reads its configuration from a TOML file and from environment variables. A superuser can change most values at run time in the settings page. This spec defines the configuration model, lists each configuration key and each environment variable, and defines the settings API.

## Scope and ownership

This spec owns:

- The configuration loader, the order of the sources, and the root class `MiraMediaConfig`.
- The list of keys, types, and code defaults.
- The list of environment variables.
- The runtime settings API, the table `system_config_override`, and the settings page.

This spec does not own:

- The behavior that a key controls. The "Owner" column in each reference table links to the spec that defines it.
- Logs, updates, version, and diagnostics routes under `/api/v1/system`. See [system](domains/system.md).
- The access rules for superusers and API tokens. See [auth](domains/auth.md) and [security](security.md).

## Concepts

| Term | Meaning |
|---|---|
| Code default | The value in the configuration class. It applies when no other source sets the key. |
| Example file | `config.example.toml`. The container copies it to `config.toml` at the first start. |
| Baseline | The values from the TOML file, the environment, and the code defaults, without runtime overrides. |
| Override | A value that a superuser saves at run time. It is stored in `system_config_override`. |
| Effective value | The baseline with the overrides applied. The running app uses it. |
| Editable section | One of the 16 sections that accept overrides. |
| Revision | A number that increases with each saved change of the overrides. |
| Mask | The text `********`, which replaces a stored secret in a response. |

## Configuration model

### File location and sources

| Priority | Source | Notes |
|---|---|---|
| 1 (highest) | Runtime overrides | Table `system_config_override`. Only for the 16 editable sections. |
| 2 | Environment variables | `MIRAMEDIA_<SECTION>__<KEY>` |
| 3 | TOML file | One file |
| 4 (lowest) | Code defaults | Configuration classes |

The app does not read a `.env` file. Docker Compose reads `.env` and passes the values to the container.

| ID | Requirement |
|---|---|
| REQ-CFG-001 | The loader must use the path in `MIRAMEDIA_CONFIG_FILE` when that variable is set. |
| REQ-CFG-002 | Without `MIRAMEDIA_CONFIG_FILE`, the loader must read `config.toml` in the folder that `MIRAMEDIA_CONFIG_DIR` names. The default folder is `/app/config`. |
| REQ-CFG-003 | The app must load with code defaults when the TOML file does not exist. |
| REQ-CFG-004 | An environment variable must win over the TOML file for the same key. |
| REQ-CFG-005 | The loader must merge sources for each key. An environment variable for one key must not remove the other keys of the same section. |
| REQ-CFG-006 | The name of an override variable must be `MIRAMEDIA_`, the section, two underscores, and the key. Each deeper level adds two underscores and a name. Names are not case-sensitive. |
| REQ-CFG-007 | An environment value for a list must be JSON, for example `MIRAMEDIA_MISC__CORS_URLS=["http://localhost:5555"]`. Exception: `misc.trusted_proxy_hosts` also accepts plain text, for example `*`. |
| REQ-CFG-008 | An unknown section or an unknown key in the TOML file must stop the start with a validation error. The sub-tables of `[cloudflare]` are an exception: the loader ignores an unknown key there. See "Known gaps". |
| REQ-CFG-009 | A TOML file with a syntax error must stop the start. |
| REQ-CFG-010 | `MiraMediaConfig` must be one shared instance in each process. |
| REQ-CFG-011 | `MiraMediaConfig.load_isolated` must read the TOML file and the environment again without a change to the shared instance. The settings code uses it to calculate the baseline. |
| REQ-CFG-102 | Only `MiraMediaConfig` must read the environment. A nested section must take its values from the TOML file, the variables with the prefix `MIRAMEDIA_`, and the stored overrides. A variable without the prefix, for example `PORT` or `PATH`, must not change a configuration key. The base class of each nested section is `SettingsSection` in `miramedia/settings_base.py`. |
| REQ-CFG-103 | A library entry in `misc.show_libraries` or `misc.movie_libraries` without `path` must stop the start with a validation error. |

Example of an environment override:

```bash
MIRAMEDIA_TORRENTS__QBITTORRENT__ENABLED=true
```

### Composition

| ID | Requirement |
|---|---|
| REQ-CFG-012 | Each domain must declare its configuration class in `miramedia/<domain>/config.py`. The classes for `[misc]` and `[imports]` are in `miramedia/config.py`. |
| REQ-CFG-013 | `MiraMediaConfig` must compose the 18 root sections: `misc`, `torrents`, `notifications`, `metadata`, `indexers`, `database`, `auth`, `requests`, `watchlists`, `subtitles`, `updates`, `cloudflare`, `imports`, `streams`, `playback`, `prune`, `viewing_sync`, and `encode`. |
| REQ-CFG-014 | A domain that has a built-in backend must name its table `native`, for example `[encode.native]`. The section `[cloudflare]` is an exception: `solver = "native"` selects the built-in solver, and its keys are directly in `[cloudflare]`. |

### Validation

| ID | Requirement |
|---|---|
| REQ-CFG-015 | `auth.token_secret` must have 32 or more characters and must not be the placeholder `CHANGE_ME_GENERATE_RANDOM_STRING`. Otherwise the start must stop, unless REQ-CFG-016 applies. |
| REQ-CFG-016 | With `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET=1`, the app must replace a refused secret with a random secret for the process. |
| REQ-CFG-017 | Without `auth.token_secret`, the app must make a random secret for the process and log a warning. |
| REQ-CFG-018 | `auth.session_lifetime` must be from 1 to 31622400 seconds. |
| REQ-CFG-019 | An entry in `auth.openid_connect.extra_scopes` must not contain a space between other characters. The app first removes spaces at the start and the end, and it drops an empty entry. |
| REQ-CFG-020 | `indexers.quality_options` and `indexers.codec_options` must each have one or more enabled options. |
| REQ-CFG-021 | `prune.apply = true` must need `prune.enabled`, one trigger (`expiry_enabled` or `space_enabled`), and one criterion that is not 0. |
| REQ-CFG-022 | `prune.space_enabled = true` must need `target_free_gb >= min_free_gb` and `min_free_gb > 0`. |
| REQ-CFG-023 | The encode section must refuse a codec, a container, a height, a CRF, or a preset outside the values in the reference table. |
| REQ-CFG-024 | `encode.window_start` and `encode.window_end` must both be `HH:MM`, or both be empty. |
| REQ-CFG-025 | When viewing sync is on, each value in `viewing_sync.jellyfin.user_map` must be a UUID, and no two entries can have the same user. The app ignores an entry with an empty Jellyfin user ID. |
| REQ-CFG-026 | An invalid `misc.timezone` in the file must not stop the start. The app must log a warning and use the process zone, then UTC. |

### Legacy keys

The loader converts some old keys so that an old file continues to load. The reference tables name the old keys that the loader accepts in each section. `normalize_legacy_overrides` in `miramedia/settings/normalize.py` converts stored overrides.

| ID | Requirement |
|---|---|
| REQ-CFG-027 | The loader must convert or remove the legacy keys that the reference tables name before validation. It does not accept the legacy keys of REQ-CFG-028 and REQ-CFG-029 in the file, except `auth.token_secret`, which is a current key. They stop the start with a validation error. See "Known gaps". |
| REQ-CFG-028 | Normalization of overrides must move `indexers.native.cloudflare_solver` and `indexers.native.cloudflare_bypass` to `cloudflare` without their key `enabled`, move a `timeout_seconds` of one indexer backend to `indexers.timeout_seconds`, and move `watchlists.continue_watching` to `playback.continue_watching`. A value that is already in the new location must win. |
| REQ-CFG-029 | Normalization of overrides must remove `torrents.native.download_path`, `notifications.enabled`, and `auth.token_secret`. |
| REQ-CFG-030 | In a stored override, an enabled quality or codec option without `score_modifier` must get 100 times this number: all enabled options minus the enabled options before it that also had no score. A disabled option without a score must get 0. An option from the legacy keys `quality_scoring_rules` or `codec_scoring_rules` gets 0 when it has no score. |

### Startup

`scripts/startup.sh` prepares the container. `MiraMediaConfig` is read when Python imports the app. The overrides load later, after the database migrations.

| ID | Requirement |
|---|---|
| REQ-CFG-031 | `scripts/startup.sh` must copy `config.example.toml` to the configuration folder when that folder has no `config.toml`. |
| REQ-CFG-032 | `scripts/startup.sh` must replace the placeholder secret with 32 random bytes in hexadecimal form. It must do this for a new file and for an existing file that still has the placeholder. |
| REQ-CFG-033 | `scripts/startup.sh` must look for the configuration folder in `MIRAMEDIA_CONFIG_DIR`, then in `CONFIG_DIR`, then use `/app/config`. |
| REQ-CFG-034 | The API process must load and apply the stored overrides during startup, before it serves requests. |
| REQ-CFG-035 | A separate scheduler process must load the same overrides (`miramedia/scheduler_entrypoint.py`). |
| REQ-CFG-036 | The filesystem checks at startup must use the folders from the baseline, because they run before the overrides load. |

## Code defaults and the example file

A new container works without an external service because the example file turns on three native backends. The code defaults alone do not download, search indexers, or accept requests. All other native backends that are on by default (metadata, subtitles, watchlists, streams, playback, and in-app notifications) are on in code.

| Key | Code default | Example file value |
|---|---|---|
| `torrents.native.enabled` | `false` | `true` |
| `indexers.native.enabled` | `false` | `true` |
| `requests.native.enabled` | `false` | `true` |
| `misc.image_directory` | `images` below the app folder | `/app/images` |
| `misc.show_directory` | `data/shows` below the app folder | `/data/shows` |
| `misc.movie_directory` | `data/movies` below the app folder | `/data/movies` |
| `misc.torrent_directory` | `data/torrents` below the app folder | `/data/torrents` |
| `misc.cors_urls` | `[]` | `["http://localhost:8000"]` |
| `misc.show_libraries` | `[]` | `Live Action` at `/data/shows/live-action` |
| `misc.movie_libraries` | `[]` | `Documentary` at `/data/movies/documentary` |
| `database.host` | `localhost` | `db` |
| `auth.token_secret` | random for each process | placeholder that `scripts/startup.sh` replaces |
| `auth.openid_connect.configuration_endpoint` | `""` | an example URL |
| `auth.openid_connect.name` | `OAuth2` | `OpenID` |
| `torrents.qbittorrent.host` | `localhost` | `http://localhost` |
| `torrents.transmission.username`, `.password` | `""` | `admin` |
| `torrents.sabnzbd.host` | `localhost` | `http://localhost` |
| `indexers.jackett.url` | `http://localhost:9696` | `http://localhost:9117` |
| `indexers.jackett.indexers` | `["all"]` | `["1337x", "torrentleech"]` |
| `indexers.title_scoring_rules` | `Reject cam/workprint`, `Reject executable payloads` | `avoid_cam`, `avoid_exe` |
| `indexers.indexer_flag_scoring_rules` | `[]` | `prefer_freeleech` (+100), `reject_nuked` (-10000) |
| `indexers.scoring_rule_sets` | `Reject low-quality sources` (two title rules) | `default` (the two title rules and the two flag rules) |
| `notifications.smtp_config` | empty host, user, password, and sender, `use_tls = false` | example values, `use_tls = true` |
| `notifications.email_notifications.emails` | `[]` | two example addresses |
| `notifications.gotify.url`, `.api_key` | not set | example URL, `""` |
| `notifications.ntfy.url` | not set | example URL |
| `notifications.pushover.api_key`, `.user` | not set | `""` |
| `viewing_sync.jellyfin.url` | `""` | `http://jellyfin:8096` |

All other keys in the example file have the code default. Many optional keys are in the example file as comments only, for example `misc.timezone`, `misc.csp_enforce`, and `auth.allow_registration`.

The keys that follow are not in the example file: `notifications.subject_prefix`, `[notifications.native]`, `metadata.desired_languages`, `metadata.check_interval_hours`, `indexers.minimum_seeders`, `indexers.maximum_seeders`, `indexers.preferred_languages`, `indexers.rejected_languages`, `indexers.recency_bonus`, `indexers.recency_decay_days`, `auth.admin_emails`, `[metadata.native.tvmaze]`, `[metadata.native.cinemeta]`, and six subtitle providers.

| ID | Requirement |
|---|---|
| REQ-CFG-037 | The example file must turn on `[torrents.native]`, `[indexers.native]`, and `[requests.native]`, so that a new container works without an external service. |
| REQ-CFG-038 | The example file must not turn on a backend that needs an external service or a credential. |
| REQ-CFG-039 | The example file must load without a validation error after the placeholder secret is replaced. |

## Configuration reference

The tables list each key of each section. "Required" means that the key has no default. A key that is described as a secret is masked in API responses. The column "Owner" links to the spec that defines the behavior.

`[section]` is one table. `[[section]]` is a list of tables, and a list in a source replaces the full default list.

### `[misc]`

The keys `preferred_quality`, `preferred_codec`, `accepted_qualities`, and `accepted_codecs` are removed on load because they moved to `[indexers]`.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `image_directory` | path | `images` below the app folder | Folder for posters and metadata images. The poster variants are in `.variants` below it. | [library](domains/library.md) |
| `show_directory` | path | `data/shows` below the app folder | Root of the "Default" show library. | [library](domains/library.md) |
| `movie_directory` | path | `data/movies` below the app folder | Root of the "Default" movie library. | [library](domains/library.md) |
| `torrent_directory` | path | `data/torrents` below the app folder | Torrent root. The native client keeps `.resume_data` in it. | [downloads](domains/downloads.md) |
| `completed_torrent_path` | string | `""` | Folder for finished downloads. An empty value means `torrent_directory`. | [downloads](domains/downloads.md) |
| `incomplete_torrent_path` | string | `"/data/torrents/incomplete"` | Folder where the native client writes a download before it moves to the completed folder. An empty value means no split. | [downloads](domains/downloads.md) |
| `frontend_url` | URL | `"http://localhost:8000/"` | Public URL of the app. Used for links in email, for the OpenID Connect redirect, and for the automatic `cookie_secure` value. | [auth](domains/auth.md) |
| `cors_urls` | list of strings | `[]` | Origins that the CORS middleware allows. Read at import of `miramedia/main.py` only. | [security](security.md) |
| `trusted_proxy_hosts` | list of strings or string | `["127.0.0.1", "::1", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]` | Hosts and networks that can set `X-Forwarded-*` headers. `"*"` trusts all. Read at import of `miramedia/main.py` only. | [security](security.md) |
| `development` | boolean | `false` | Forces the DEBUG log level at startup and stops the report of available updates. | [system](domains/system.md) |
| `timezone` | string | `""` | IANA zone for air dates and the upcoming window. An empty value uses the process zone (`TZ`). | [library](domains/library.md) |
| `continuous_download` | boolean | `true` | Global default for automatic download. A show or a movie can override it. | [downloads](domains/downloads.md) |
| `quality_upgrades` | boolean | `false` | Lets automatic download fetch a better resolution of a movie that already has a file. | [downloads](domains/downloads.md) |
| `upgrade_until_quality` | string, optional | not set | Name of the quality option at which movie upgrades stop. No value means the highest enabled option. | [downloads](domains/downloads.md) |
| `download_specials` | boolean | `false` | Includes season 0 in automatic download. When off, season 0 is skipped. | [library](domains/library.md) |
| `auto_download_interval_hours` | integer | `1` | Schedule interval of the two automatic download tasks. | [background jobs](background-jobs.md) |
| `cleanup_after_import` | boolean | `true` | Removes the torrent from the download client after a successful import. | [imports](domains/imports.md) |
| `log_retention_days` | integer | `30` | The nightly task deletes activity log rows that are older than this. `0` or less stops the deletion. | [system](domains/system.md) |
| `indexer_query_result_retention_days` | integer | `7` | The nightly task deletes cached search rows that are older than this. `0` or less stops the deletion. | [indexers](domains/indexers.md) |
| `import_sweep_interval_minutes` | integer | `5` | Schedule interval of the two import sweep tasks. The minimum is 1. | [background jobs](background-jobs.md) |
| `release_feeds_enabled` | boolean | `false` | Turns on the observe-only release feed poll. | [feeds](domains/feeds.md) |
| `release_feeds_poll_interval_minutes` | integer | `15` | Schedule interval of the release feed poll. The minimum is 1. | [feeds](domains/feeds.md) |
| `release_feeds_maxage_days` | integer | `2` | Drops dated feed items that are older than this. | [feeds](domains/feeds.md) |
| `integrity_check_enabled` | boolean | `false` | Turns on the stored SHA1 values and the periodic audit of imported files. | [downloads](domains/downloads.md) |
| `integrity_check_interval_hours` | integer | `168` | Schedule interval of the integrity audit. | [background jobs](background-jobs.md) |
| `auto_pick_confidence_threshold` | float | `0.8` | Confidence at which the Imports page shows "Pick" as the primary action. Below it, the scan can also search providers. | [imports](domains/imports.md) |
| `metrics_public` | boolean | `false` | Lets `/api/v1/metrics` answer without a superuser login. Read at import of `miramedia/main.py` only. | [system](domains/system.md) |
| `csp_enabled` | boolean | `true` | Sends the Content Security Policy header. | [security](security.md) |
| `csp_enforce` | boolean | `false` | Sends the policy as an enforcing header. | [security](security.md) |

### `[[misc.show_libraries]]`

One table for each extra show library. The code default is an empty list.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Name of the show library. A show and a scoring rule set refer to this name. | [library](domains/library.md) |
| `path` | string | required | Folder of the show library inside the container. | [library](domains/library.md) |

### `[[misc.movie_libraries]]`

One table for each extra movie library. The code default is an empty list.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Name of the movie library. A movie and a scoring rule set refer to this name. | [library](domains/library.md) |
| `path` | string | required | Folder of the movie library inside the container. | [library](domains/library.md) |

### `[misc.naming]`

Folder placeholders: `{title}`, `{year}`, `{provider_tag}`, `{imdb_id}`, `{provider}`, `{provider_id}`. The full placeholder rules are in [library](domains/library.md).

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `movie_folder_format` | string | `"{title} ({year}) {provider_tag}"` | Template for a movie folder. | [library](domains/library.md) |
| `show_folder_format` | string | `"{title} ({year}) {provider_tag}"` | Template for a show folder. | [library](domains/library.md) |
| `season_folder_format` | string | `"Season {season_number}"` | Template for a season folder. | [library](domains/library.md) |
| `movie_file_format` | string | `"{title} ({year}){suffix}"` | Template for a movie file name without the extension. | [library](domains/library.md) |
| `episode_file_format` | string | `"{show_title} S{season_number:02d}E{episode_number:02d}{suffix}"` | Template for an episode file name without the extension. | [library](domains/library.md) |

### `[streams]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns playback in the browser on or off. When off, the stream routes answer 503. | [streaming and playback](domains/streaming-and-playback.md) |
| `downloads` | boolean | `true` | Permits file downloads with `?download=true`. Independent of `enabled`. | [streaming and playback](domains/streaming-and-playback.md) |
| `hls_cache_max_gb` | float | `20.0` | Size limit for the nightly HLS cache sweep. `0` or less stops the sweep. | [streaming and playback](domains/streaming-and-playback.md) |
| `hls_cache_max_age_days` | integer | `30` | Age limit for the nightly HLS cache sweep. `0` or less stops the sweep. | [streaming and playback](domains/streaming-and-playback.md) |
| `max_transcodes` | integer | `2` | Videos that the server converts for the browser at the same time. `0` means no limit. | [streaming and playback](domains/streaming-and-playback.md) |

### `[playback]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `continue_watching` | boolean | `true` | Turns the Continue Watching row and its route on or off. | [streaming and playback](domains/streaming-and-playback.md) |

### `[encode]`

Encode is on when `[encode.native] enabled` is on.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `target_video_codec` | string | `"h264"` | Target video codec: `h264` or `h265`. | [encode](domains/encode.md) |
| `target_audio_codec` | string | `"aac"` | Target audio codec: `aac` or `copy`. | [encode](domains/encode.md) |
| `target_container` | string | `"mp4"` | Target container: `mp4`, `mkv`, or `keep`. | [encode](domains/encode.md) |
| `max_height` | integer | `0` | Maximum output height: `0`, `480`, `720`, `1080`, or `2160`. `0` keeps the source height. | [encode](domains/encode.md) |
| `reencode_hdr` | boolean | `false` | Permits the encode of HDR files. When off, HDR files are skipped. | [encode](domains/encode.md) |
| `max_concurrent` | integer | `1` | Number of encodes that run at the same time, from 1 to 8. | [encode](domains/encode.md) |
| `window_start` | string | `""` | Start of the daily encode window, `HH:MM` local time. Set both window keys or neither. | [encode](domains/encode.md) |
| `window_end` | string | `""` | End of the daily encode window, `HH:MM` local time. | [encode](domains/encode.md) |
| `scan_interval_hours` | integer | `24` | Schedule interval of the encode scan task. The minimum is 1. | [encode](domains/encode.md) |
| `replace_only_if_smaller` | boolean | `false` | Keeps the source file when the output is not smaller. | [encode](domains/encode.md) |

### `[encode.native]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on local ffmpeg encodes. This replaces library files. | [encode](domains/encode.md) |
| `crf` | integer | `20` | ffmpeg CRF value, from 0 to 51. | [encode](domains/encode.md) |
| `preset` | string | `"medium"` | ffmpeg preset, from `ultrafast` to `veryslow`. Other names are refused. | [encode](domains/encode.md) |

### `[viewing_sync]`

This section is not a runtime settings section. Change it in the file or the environment and restart.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the viewing-state dry run. | [viewing sync](domains/viewing-sync.md) |
| `poll_interval_minutes` | integer | `60` | Schedule interval of the dry run. The minimum is 1. | [viewing sync](domains/viewing-sync.md) |
| `retention_days` | integer | `14` | Deletes proposals and quarantine rows that are older than this. `0` or less stops the deletion. | [viewing sync](domains/viewing-sync.md) |
| `retention_min_rows` | integer | `5000` | No deletion occurs while a table has this number of rows or fewer. | [viewing sync](domains/viewing-sync.md) |

### `[viewing_sync.jellyfin]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `url` | string | `""` | Base URL of the Jellyfin server. | [viewing sync](domains/viewing-sync.md) |
| `api_key` | string | `""` | Jellyfin API key. A secret. | [viewing sync](domains/viewing-sync.md) |
| `allow_private_network` | boolean | `true` | Permits a private network address in `url`. | [viewing sync](domains/viewing-sync.md) |
| `allow_insecure_transport` | boolean | `true` | Permits HTTP in `url`. | [viewing sync](domains/viewing-sync.md) |
| `timeout_seconds` | integer | `30` | Timeout for a Jellyfin request. | [viewing sync](domains/viewing-sync.md) |
| `user_map` | table of strings | empty | Table `[viewing_sync.jellyfin.user_map]`. Maps a Jellyfin user GUID to a MiraMedia `user.id`. Two GUIDs cannot map to the same user. | [viewing sync](domains/viewing-sync.md) |

### `[database]`

This section is not a runtime settings section. Change it in the file or the environment and restart.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `host` | string | `"localhost"` | PostgreSQL host. | [data model](data-model.md) |
| `port` | integer | `5432` | PostgreSQL port. | [data model](data-model.md) |
| `user` | string | `"miramedia"` | PostgreSQL user. | [data model](data-model.md) |
| `password` | string | `"miramedia"` | PostgreSQL password. A secret. | [data model](data-model.md) |
| `dbname` | string | `"miramedia"` | Database name. The DBOS schema `dbos` is in the same database. | [data model](data-model.md) |

### `[auth]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `token_secret` | string | random for each process | Key that signs session and reset tokens. Minimum 32 characters. The placeholder is refused. Without a value, each process makes a random key and sessions end at a restart. | [auth](domains/auth.md) |
| `session_lifetime` | integer | `86400` | Session length in seconds, from 1 to 31622400 (366 days). | [auth](domains/auth.md) |
| `admin_emails` | list of strings | `[]` | Deprecated. List for the one-time superuser promotion of existing verified users at startup. Not in the example file. | [auth](domains/auth.md) |
| `email_password_resets` | boolean | `false` | Sends password reset links by email. Needs `[notifications.smtp_config]`. | [auth](domains/auth.md) |
| `allow_registration` | boolean | `false` | Permits open registration when password login is available. | [auth](domains/auth.md) |
| `cookie_secure` | boolean, optional | not set | Sets the `Secure` cookie flag. No value means: on when `misc.frontend_url` starts with `https://`. | [auth](domains/auth.md) |

### `[auth.openid_connect]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `client_id` | string | `""` | Client ID at the provider. | [auth](domains/auth.md) |
| `client_secret` | string | `""` | Client secret. A secret. | [auth](domains/auth.md) |
| `configuration_endpoint` | string | `""` | URL of the discovery document. | [auth](domains/auth.md) |
| `enabled` | boolean | `false` | Turns on login with OpenID Connect. | [auth](domains/auth.md) |
| `name` | string | `"OAuth2"` | Provider name on the login page. | [auth](domains/auth.md) |
| `extra_scopes` | list of strings | `[]` | Scopes in addition to `openid email profile`. An entry cannot contain a space. | [auth](domains/auth.md) |
| `groups_claim` | string | `"groups"` | Claim that lists the groups of the user. An empty value becomes `groups`. | [auth](domains/auth.md) |
| `admin_groups` | list of strings | `[]` | Members of these groups become superusers at login, and other OpenID Connect users lose the role. An empty list changes no roles. | [auth](domains/auth.md) |
| `disable_password_login` | boolean | `false` | Refuses password login while OpenID Connect is active. `MIRAMEDIA_FORCE_PASSWORD_LOGIN=1` cancels it. | [auth](domains/auth.md) |

### `[notifications]`

The shipped example file has the section header only.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `subject_prefix` | string | `""` | Text in front of each notification title. Read at each send. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.native]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns the in-app notification page and the bell on or off. | [notifications and events](domains/notifications-and-events.md) |
| `retention_days` | integer | `30` | The nightly task deletes read notifications that are older than this. `0` or less stops the deletion. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.smtp_config]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `smtp_host` | string | `""` | SMTP host for notification and password reset email. | [notifications and events](domains/notifications-and-events.md) |
| `smtp_port` | integer | `587` | SMTP port. | [notifications and events](domains/notifications-and-events.md) |
| `smtp_user` | string | `""` | SMTP user. | [notifications and events](domains/notifications-and-events.md) |
| `smtp_password` | string | `""` | SMTP password. A secret. | [notifications and events](domains/notifications-and-events.md) |
| `from_email` | string | `""` | Sender address. | [notifications and events](domains/notifications-and-events.md) |
| `use_tls` | boolean | `false` | Encrypts the connection before login: implicit TLS on port 465, STARTTLS on other ports. When it is `false`, the connection is plain text. | [notifications and events](domains/notifications-and-events.md) |
| `allow_self_signed` | boolean | `false` | Skips the check of the certificate and the host name of the mail server. It has an effect only with `use_tls`. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.email_notifications]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the email provider. | [notifications and events](domains/notifications-and-events.md) |
| `emails` | list of strings | `[]` | Addresses that receive notifications. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.gotify]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the Gotify provider. | [notifications and events](domains/notifications-and-events.md) |
| `api_key` | string, optional | not set | Gotify application token. A secret. | [notifications and events](domains/notifications-and-events.md) |
| `url` | string, optional | not set | Gotify server URL without a trailing slash. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.ntfy]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the ntfy provider. | [notifications and events](domains/notifications-and-events.md) |
| `url` | string, optional | not set | ntfy topic URL without a trailing slash. | [notifications and events](domains/notifications-and-events.md) |

### `[notifications.pushover]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the Pushover provider. | [notifications and events](domains/notifications-and-events.md) |
| `api_key` | string, optional | not set | Pushover application token. A secret. | [notifications and events](domains/notifications-and-events.md) |
| `user` | string, optional | not set | Pushover user key. | [notifications and events](domains/notifications-and-events.md) |

### `[requests]`

Requests are on when `[requests.native]` or `[requests.seerr]` is on. A legacy key `enabled = true` becomes `[requests.native] enabled = true`. A legacy key `auto_approve_superuser` is removed.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `auto_approve_users` | boolean | `false` | Approves requests from regular users without a review. Superuser requests are always approved. | [requests](domains/requests.md) |
| `fulfill_interval_hours` | integer | `2` | Schedule interval of the task that fulfills approved requests. | [requests](domains/requests.md) |

### `[requests.native]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the built-in request backend. | [requests](domains/requests.md) |

### `[requests.seerr]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the Overseerr or Jellyseerr sync. | [requests](domains/requests.md) |
| `url` | string | `""` | Seerr base URL. | [requests](domains/requests.md) |
| `api_key` | string | `""` | Seerr API key. A secret. | [requests](domains/requests.md) |

### `[watchlists]`

Watchlists are on when `[watchlists.native] enabled` is on.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `auto_remove_watched` | boolean | `false` | Removes watched media from the custom lists of the user. | [watchlists](domains/watchlists.md) |
| `max_lists_per_user` | integer | `0` | Maximum number of lists for each user. `0` means no limit. | [watchlists](domains/watchlists.md) |
| `max_items_per_list` | integer | `0` | Maximum number of items in each list. `0` means no limit. | [watchlists](domains/watchlists.md) |

### `[watchlists.native]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Master switch for all watchlist features. | [watchlists](domains/watchlists.md) |
| `custom_lists` | boolean | `true` | Turns on the private lists that users make. | [watchlists](domains/watchlists.md) |
| `watch_next` | boolean | `true` | Turns on Watch Next. | [watchlists](domains/watchlists.md) |
| `watch_next_include_specials` | boolean | `false` | Default for season 0 in the Watch Next queue. | [streaming and playback](domains/streaming-and-playback.md) |
| `upcoming` | boolean | `true` | Turns on the Upcoming schedule. | [watchlists](domains/watchlists.md) |
| `upcoming_default_past_days` | integer | `0` | Days before today in the default Upcoming window. | [library](domains/library.md) |
| `upcoming_default_future_days` | integer | `30` | Days after today in the default Upcoming window. | [library](domains/library.md) |

### `[torrents]`

No scalar keys. The section contains the four client tables. At most one torrent client and one Usenet client are active.

### `[torrents.qbittorrent]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `host` | string | `"localhost"` | qBittorrent host. The example includes the scheme. MiraMedia uses only the scheme that the host contains. | [downloads](domains/downloads.md) |
| `port` | integer | `8080` | qBittorrent Web UI port. | [downloads](domains/downloads.md) |
| `username` | string | `"admin"` | qBittorrent user. | [downloads](domains/downloads.md) |
| `password` | string | `"admin"` | qBittorrent password. A secret. | [downloads](domains/downloads.md) |
| `enabled` | boolean | `false` | Turns on qBittorrent. It has priority over Transmission and the native client. | [downloads](domains/downloads.md) |
| `category_name` | string | `"MiraMedia"` | Category for torrents that MiraMedia adds. | [downloads](domains/downloads.md) |
| `category_save_path` | string | `""` | Save path of the category, as qBittorrent sees it. | [downloads](domains/downloads.md) |

### `[torrents.transmission]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `path` | string | `"/transmission/rpc"` | RPC path. | [downloads](domains/downloads.md) |
| `https_enabled` | boolean | `true` | Uses HTTPS for the RPC connection. | [downloads](domains/downloads.md) |
| `host` | string | `"localhost"` | Transmission host without a scheme. | [downloads](domains/downloads.md) |
| `port` | integer | `9091` | Transmission RPC port. | [downloads](domains/downloads.md) |
| `username` | string | `""` | Transmission user. | [downloads](domains/downloads.md) |
| `password` | string | `""` | Transmission password. A secret. | [downloads](domains/downloads.md) |
| `enabled` | boolean | `false` | Turns on Transmission. Used when qBittorrent is off or fails to start. | [downloads](domains/downloads.md) |

### `[torrents.sabnzbd]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `host` | string | `"localhost"` | SABnzbd host. The client refuses a value without `http://` or `https://`. | [downloads](domains/downloads.md) |
| `port` | integer | `8080` | SABnzbd port. | [downloads](domains/downloads.md) |
| `api_key` | string | `""` | SABnzbd API key. A secret. | [downloads](domains/downloads.md) |
| `enabled` | boolean | `false` | Turns on SABnzbd for Usenet results. | [downloads](domains/downloads.md) |
| `base_path` | string | `"/api"` | Path of the SABnzbd API. | [downloads](domains/downloads.md) |
| `verify_tls` | boolean | `true` | Checks the TLS certificate of an `https://` host. The value `false` permits a self-signed certificate. The download client and the connection test use the value. | [downloads](domains/downloads.md) |

### `[torrents.native]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the built-in libtorrent client. Used when no external torrent client is active. | [downloads](domains/downloads.md) |
| `listen_port_start` | integer | `6881` | BitTorrent listen port. It must match the port that Docker publishes. | [downloads](domains/downloads.md) |
| `max_download_rate` | integer | `0` | Download limit in KB/s. `0` means no limit. | [downloads](domains/downloads.md) |
| `max_upload_rate` | integer | `0` | Upload limit in KB/s. `0` means no limit. | [downloads](domains/downloads.md) |

### `[indexers]`

The legacy lists `quality_scoring_rules` and `codec_scoring_rules` become `quality_options` and `codec_options`.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `timeout_seconds` | integer | `60` | HTTP timeout for Prowlarr, Jackett, and native sites. | [indexers](domains/indexers.md) |
| `minimum_seeders` | integer | `0` | Drops torrent results with fewer seeders. `0` turns it off. | [indexers](domains/indexers.md) |
| `maximum_seeders` | integer | `0` | Drops torrent results with more seeders. `0` turns it off. | [indexers](domains/indexers.md) |
| `min_size_mb` | integer | `0` | Drops smaller results before scoring. `0` means no limit. | [indexers](domains/indexers.md) |
| `max_size_mb` | integer | `0` | Drops larger results before scoring. `0` means no limit. | [indexers](domains/indexers.md) |
| `preferred_languages` | list of strings | `[]` | Languages that raise the score of a result. | [indexers](domains/indexers.md) |
| `rejected_languages` | list of strings | `[]` | Languages that cause a result to be rejected. | [indexers](domains/indexers.md) |
| `recency_bonus` | integer | `0` | Maximum score bonus for a new release. `0` turns it off. | [indexers](domains/indexers.md) |
| `recency_decay_days` | integer | `30` | Days until the recency bonus reaches 0. | [indexers](domains/indexers.md) |

### `[indexers.prowlarr]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on Prowlarr. | [indexers](domains/indexers.md) |
| `api_key` | string | `""` | Prowlarr API key. A secret. | [indexers](domains/indexers.md) |
| `url` | string | `"http://localhost:9696"` | Prowlarr base URL. | [indexers](domains/indexers.md) |
| `allow_private_network` | boolean | `true` | Permits torrent files from the host and port of `url` when that address is private. | [downloads](domains/downloads.md) |

### `[indexers.jackett]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on Jackett. | [indexers](domains/indexers.md) |
| `api_key` | string | `""` | Jackett API key. A secret. | [indexers](domains/indexers.md) |
| `url` | string | `"http://localhost:9696"` | Jackett base URL. | [indexers](domains/indexers.md) |
| `allow_private_network` | boolean | `true` | Permits torrent files from the host and port of `url` when that address is private. | [downloads](domains/downloads.md) |
| `indexers` | list of strings | `["all"]` | Jackett indexer names to query. | [indexers](domains/indexers.md) |

### `[indexers.native]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the built-in site search. | [indexers](domains/indexers.md) |
| `max_concurrent_searches` | integer | `5` | Number of parallel site searches. Also limits the browser tabs of the Cloudflare bypass. | [indexers](domains/indexers.md) |
| `allow_private_network` | boolean | `false` | Permits torrent files from each private address that a search result names. | [downloads](domains/downloads.md) |
| `disabled_sites` | list of strings | `[]` | No code reads this key. See [Known gaps](#known-gaps). | [indexers](domains/indexers.md) |

### `[[indexers.native.custom_torznab_sites]]`

Not in the shipped example file.

The code default is an empty list. No code outside the settings module reads this list. Custom Torznab sites that work are rows in the database, see [indexers](domains/indexers.md).

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | `""` | Site name. | [indexers](domains/indexers.md) |
| `url` | string | `""` | Torznab URL. | [indexers](domains/indexers.md) |
| `api_key` | string | `""` | Torznab API key. A secret. | [indexers](domains/indexers.md) |
| `supports_tv` | boolean | `true` | Site has TV releases. | [indexers](domains/indexers.md) |
| `supports_movies` | boolean | `true` | Site has movie releases. | [indexers](domains/indexers.md) |
| `categories_tv` | string | `"5000"` | Torznab category for TV. | [indexers](domains/indexers.md) |
| `categories_movies` | string | `"2000"` | Torznab category for movies. | [indexers](domains/indexers.md) |
| `cloudflare_protected` | boolean | `false` | Site needs the Cloudflare bypass. | [indexers](domains/indexers.md) |

### `[[indexers.quality_options]]`

At least one option must be enabled. The code default has four options: `4K (UHD)` (400), `1080p (Full HD)` (300), `720p (HD)` (200), and `SD` (100). A list in the file replaces the whole default list.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Option name. Media preferences refer to it. | [indexers](domains/indexers.md) |
| `keywords` | list of strings | required | Whole words that identify the quality in a title. The first enabled option that matches wins. | [indexers](domains/indexers.md) |
| `score_modifier` | integer | `0` | Score that a match adds. | [indexers](domains/indexers.md) |
| `enabled` | boolean | `true` | A disabled option is not matched. A result that matches no enabled option is dropped. | [indexers](domains/indexers.md) |

### `[[indexers.codec_options]]`

At least one option must be enabled. The code default has three options: `H.265 (HEVC)` (300), `H.264 (AVC)` (200), and `AV1` (100).

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Option name. Media preferences refer to it. | [indexers](domains/indexers.md) |
| `keywords` | list of strings | required | Whole words that identify the codec in a title. | [indexers](domains/indexers.md) |
| `score_modifier` | integer | `0` | Score that a match adds. | [indexers](domains/indexers.md) |
| `enabled` | boolean | `true` | A disabled option is not matched. | [indexers](domains/indexers.md) |

### `[[indexers.title_scoring_rules]]`

The code default has two rules with a score of -10000: `Reject cam/workprint` and `Reject executable payloads`.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Rule name. A rule set refers to it. | [indexers](domains/indexers.md) |
| `score_modifier` | integer | `0` | Score that a match adds. | [indexers](domains/indexers.md) |
| `enabled` | boolean | `true` | Turns the rule on or off. | [indexers](domains/indexers.md) |
| `keywords` | list of strings | required | Words to find in the release title. | [indexers](domains/indexers.md) |

### `[[indexers.indexer_flag_scoring_rules]]`

The code default is an empty list.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Rule name. A rule set refers to it. | [indexers](domains/indexers.md) |
| `score_modifier` | integer | `0` | Score that a match adds. | [indexers](domains/indexers.md) |
| `enabled` | boolean | `true` | Turns the rule on or off. | [indexers](domains/indexers.md) |
| `flags` | list of strings | required | Indexer flags to find, for example `freeleech`. | [indexers](domains/indexers.md) |

### `[[indexers.scoring_rule_sets]]`

The code default has one rule set, `Reject low-quality sources`, for `ALL_TV` and `ALL_MOVIES`, with the two default title rules.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `name` | string | required | Rule set name. | [indexers](domains/indexers.md) |
| `libraries` | list of strings | `[]` | Library names. `ALL_TV` and `ALL_MOVIES` select all libraries of one kind. | [indexers](domains/indexers.md) |
| `rule_names` | list of strings | `[]` | Names of the title rules and flag rules to apply. A rule that is in no rule set has no effect. | [indexers](domains/indexers.md) |

### `[subtitles]`

Subtitles are on when `[subtitles.native]` or `[subtitles.bazarr]` is on. A legacy key `enabled = false` turns off each backend that does not set its own `enabled` value.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `desired_languages` | list of strings | `["en"]` | ISO 639-1 codes of the subtitle languages to find. | [subtitles](domains/subtitles.md) |

### `[subtitles.native]`

The sections `bsplayer` and `opensubtitles` are removed on load because those providers are gone.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on the built-in subtitle search. | [subtitles](domains/subtitles.md) |
| `scan_interval_hours` | integer | `6` | Schedule interval of the missing subtitle scan. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.gestdown]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.tvsubtitles]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.yifysubtitles]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subtitlecat]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subf2m]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.isubtitles]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.my_subs]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.embeddedsubtitles]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.opensubtitlescom]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. It also needs `username` and `password`. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Provider user. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Provider password. A secret. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.addic7ed]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. It also needs `username` and `password`. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Provider user. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Provider password. A secret. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subdl]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. It also needs `api_key`. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Provider API key. A secret. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subsource]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. It also needs `api_key`. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Provider API key. A secret. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.napiprojekt]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subtis]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.native.subtitulamos]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on this provider. | [subtitles](domains/subtitles.md) |
| `username` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `password` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Not used by this provider. | [subtitles](domains/subtitles.md) |

### `[subtitles.bazarr]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the Bazarr integration. | [subtitles](domains/subtitles.md) |
| `url` | string | `""` | Bazarr base URL for outgoing calls. | [subtitles](domains/subtitles.md) |
| `api_key` | string | `""` | Bazarr API key for outgoing calls. A secret. | [subtitles](domains/subtitles.md) |
| `shim_api_key` | string | `""` | Key that Bazarr sends to the Sonarr and Radarr shim. A secret. Without a value the shim answers 401. | [subtitles](domains/subtitles.md) |

### `[updates]`

The legacy keys `allow_in_app_apply`, `docker_socket_path`, and `container_name` are removed with a log warning.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on the check for new releases. | [system](domains/system.md) |
| `repo` | string | `"miramedia-app/miramedia"` | GitHub `owner/repo` for the releases API. | [system](domains/system.md) |
| `check_interval_hours` | integer | `24` | Schedule interval of the update check. | [system](domains/system.md) |
| `include_prereleases` | boolean | `false` | Includes prereleases. | [system](domains/system.md) |
| `cache_ttl_seconds` | integer | `3600` | Cache time of a release result. Read when the update service starts in the process. | [system](domains/system.md) |
| `request_timeout_seconds` | integer | `10` | Timeout of the GitHub request. | [system](domains/system.md) |
| `image_repository` | string | `"ghcr.io/miramedia-app/miramedia"` | Image name that the version route reports. | [system](domains/system.md) |
| `image_tag` | string | `"latest"` | Image tag that the version route reports. | [system](domains/system.md) |
| `notify_on_new_version` | boolean | `false` | Sends a notification when the scheduled check finds a new version. | [system](domains/system.md) |

### `[metadata]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `desired_languages` | list of strings | `["en"]` | ISO 639-1 codes of the metadata languages. Not in the example file. | [metadata](domains/metadata.md) |
| `check_interval_hours` | integer | `24` | Age at which the metadata of a title is due for a refresh. Not in the example file. | [metadata](domains/metadata.md) |
| `failure_backoff_hours` | integer | `6` | Wait time after a provider failure. The minimum is 1. | [metadata](domains/metadata.md) |

### `[metadata.native]`

The class has no scalar key. A legacy key `enabled` in the file is copied to `[metadata.native.tvmaze]` and `[metadata.native.cinemeta]` when those tables do not set their own value. The shipped example file uses the legacy key (`enabled = true`).

### `[metadata.native.tvmaze]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on TVmaze for shows. | [metadata](domains/metadata.md) |

### `[metadata.native.cinemeta]`

Not in the shipped example file.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `true` | Turns on Cinemeta for movies and trending. | [metadata](domains/metadata.md) |

### `[metadata.tmdb]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on TMDB. It also needs `api_key`. | [metadata](domains/metadata.md) |
| `api_key` | string | `""` | TMDB API key. A secret. | [metadata](domains/metadata.md) |
| `primary_languages` | list of strings | `[]` | Languages in which TMDB keeps the original title. | [metadata](domains/metadata.md) |
| `default_language` | string | `"en"` | TMDB language for all other titles. | [metadata](domains/metadata.md) |

### `[metadata.tvdb]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on TVDB. It also needs `api_key`. | [metadata](domains/metadata.md) |
| `api_key` | string | `""` | TVDB API key. A secret. | [metadata](domains/metadata.md) |

### `[cloudflare]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Master switch for the bypass. When off, no browser starts and no solver is called. | [indexers](domains/indexers.md) |
| `solver` | string | `"native"` | Solver: `native`, `remote`, `byparr`, `flaresolverr`, `browser_run`, or `firecrawl`. The model does not check the name. | [indexers](domains/indexers.md) |
| `proxy` | string | `""` | Proxy URL for replayed requests and sidecar solvers. | [indexers](domains/indexers.md) |
| `browser_path` | string | `""` | Path of the Chromium binary. An empty value means automatic detection. | [indexers](domains/indexers.md) |
| `cookie_ttl_seconds` | integer | `1800` | Life of a solved session. | [indexers](domains/indexers.md) |
| `impersonate_profile` | string | `"chrome131"` | curl_cffi browser profile for replayed requests. | [indexers](domains/indexers.md) |
| `warmup_on_startup` | boolean | `true` | Starts the browser at startup when the bypass is on. | [indexers](domains/indexers.md) |
| `browser_launch_timeout_seconds` | float | `240.0` | Limit for the browser start. | [indexers](domains/indexers.md) |
| `page_load_timeout_seconds` | integer | `150` | Limit for one page load. | [indexers](domains/indexers.md) |
| `challenge_wait_seconds` | float | `10.0` | Wait for the challenge script before the first attempt. | [indexers](domains/indexers.md) |
| `solve_timeout_seconds` | integer | `180` | Limit for the solve step. The total limit is the sum of the four time keys. | [indexers](domains/indexers.md) |

### `[cloudflare.remote]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `endpoint` | string | `""` | DevTools URL of a Chrome on another host. | [indexers](domains/indexers.md) |

### `[cloudflare.byparr]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `url` | string | `"http://byparr:8191"` | Byparr URL. | [indexers](domains/indexers.md) |

### `[cloudflare.flaresolverr]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `url` | string | `"http://flaresolverr:8191"` | FlareSolverr URL. | [indexers](domains/indexers.md) |

### `[cloudflare.browser_run]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `account_id` | string | `""` | Cloudflare account ID. | [indexers](domains/indexers.md) |
| `api_token` | string | `""` | Cloudflare API token. A secret. | [indexers](domains/indexers.md) |

### `[cloudflare.firecrawl]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `api_key` | string | `""` | Firecrawl API key. A secret. | [indexers](domains/indexers.md) |
| `base_url` | string | `"https://api.firecrawl.dev"` | Firecrawl base URL. | [indexers](domains/indexers.md) |

### `[imports]`

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `provider_search_on_scan` | boolean | `true` | Searches metadata providers when a scanned folder has no strong match in the library. | [imports](domains/imports.md) |
| `provider_search_max_results` | integer | `5` | Maximum number of provider candidates for each folder. | [imports](domains/imports.md) |
| `auto_import_on_scan` | boolean | `false` | Imports the best match of a scan without a review. | [imports](domains/imports.md) |
| `auto_import_min_confidence` | float | `0.9` | Minimum confidence for that automatic import. | [imports](domains/imports.md) |
| `auto_scan_enabled` | boolean | `false` | Turns on the periodic library scan. | [imports](domains/imports.md) |
| `auto_scan_interval_hours` | integer | `6` | Schedule interval of the periodic library scan. | [imports](domains/imports.md) |

### `[prune]`

The model refuses `apply` without `enabled`, without a trigger, or without a criterion.

| Key | Type | Code default | Effect | Owner |
|---|---|---|---|---|
| `enabled` | boolean | `false` | Turns on the scheduled prune run. | [prune](domains/prune.md) |
| `apply` | boolean | `false` | Deletes the selected files. When off, a run is a preview. Needs `enabled`, a trigger, and a criterion. | [prune](domains/prune.md) |
| `include_movies` | boolean | `true` | Includes movies. | [prune](domains/prune.md) |
| `include_episodes` | boolean | `true` | Includes episodes. | [prune](domains/prune.md) |
| `watched_days` | integer | `0` | Days since the title was watched. `0` turns the criterion off. | [prune](domains/prune.md) |
| `play_count` | integer | `0` | Minimum number of plays. `0` turns the criterion off. | [prune](domains/prune.md) |
| `added_days` | integer | `0` | Days since the import. `0` turns the criterion off. | [prune](domains/prune.md) |
| `released_days` | integer | `0` | Days since the release. `0` turns the criterion off. | [prune](domains/prune.md) |
| `watched_by` | `any` or `all` | `"all"` | Applies the watch criteria to `all` users or to `any` user. | [prune](domains/prune.md) |
| `grace_days` | integer | `7` | Extra days after all criteria match. | [prune](domains/prune.md) |
| `expiry_enabled` | boolean | `false` | Trigger: selects each eligible title. | [prune](domains/prune.md) |
| `space_enabled` | boolean | `false` | Trigger: selects titles when a volume is low on free space. Needs `target_free_gb >= min_free_gb > 0`. | [prune](domains/prune.md) |
| `min_free_gb` | float | `0.0` | Free space below which a space run starts. | [prune](domains/prune.md) |
| `target_free_gb` | float | `0.0` | Free space at which a space run stops. | [prune](domains/prune.md) |
| `max_deletes_per_run` | integer | `50` | Maximum number of titles in one run. The minimum is 1. | [prune](domains/prune.md) |
| `keep_latest_episode` | boolean | `true` | Protects the latest imported episode of each show. | [prune](domains/prune.md) |
| `protect_watchlisted` | boolean | `true` | Protects titles on a custom watchlist. | [prune](domains/prune.md) |
| `notify` | boolean | `true` | Sends a summary after a run that selects titles. | [prune](domains/prune.md) |

## Environment variables

Each key in the configuration reference can also be set with `MIRAMEDIA_<SECTION>__<KEY>`. A name without the prefix does not change a configuration key (REQ-CFG-102). The variables below are not configuration keys. The app reads them from the process environment, and a change needs a restart.

Column "Example" shows whether the variable is in `.env.example`.

### Paths and process

| Variable | Default | Effect | Example |
|---|---|---|---|
| `MIRAMEDIA_CONFIG_FILE` | not set | Full path of the TOML file. | No |
| `MIRAMEDIA_CONFIG_DIR` | `/app/config` | Folder that contains `config.toml`. | No |
| `CONFIG_DIR` | not set | Second choice for the folder. Only `scripts/startup.sh` reads it. | No |
| `PORT` | `8000` | Port of the web server in the container. | No |
| `BASE_PATH` | `""` | URL prefix when the app is behind a path. Also used at frontend build time. | No |
| `FRONTEND_FILES_DIR` | not set | Folder of the static frontend. The Docker image sets it. | No |
| `MIRAMEDIA_DISABLE_FRONTEND_MOUNT` | off | `true` stops the API from serving the frontend. | Yes |
| `FRONTEND_FOLLOW_SYMLINKS` | off | `true` lets the frontend mount follow symlinks. | No |
| `TZ` | set by the host | Process time zone. Used when `misc.timezone` is empty. | Yes |
| `DISPLAY` | set by `scripts/startup.sh` | X display for the headed Chromium of the Cloudflare bypass. | No |
| `DATABASE_URL` | not set | Database URL for migrations and for `scripts/migration_head_audit.py`. The running app uses `[database]`. | No |
| `MIRAMEDIA_LOG_LEVEL` | `INFO` | Log level of the app. | Yes |
| `MIRAMEDIA_LOG_FILE` | `/app/config/miramedia.log` | Path of the log file. | Yes |
| `MIRAMEDIA_WEB_WORKERS` | `1` | Number of web worker processes. Only 1 is supported. The limits for login, password reset, registration, and verification are divided by it. | Yes |
| `MIRAMEDIA_SCHEDULER_DISABLED` | `false` | `true` stops the scheduler in this process. Use it with a separate scheduler container. | Yes |
| `MIRAMEDIA_EVENT_BRIDGE_DISABLED` | `false` | `true` stops the PostgreSQL event bridge between processes. | Yes |

### Escape hatches

| Variable | Default | Effect | Example |
|---|---|---|---|
| `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET` | not set | `1` accepts a placeholder or short secret and replaces it with a random secret for the process. | No |
| `MIRAMEDIA_FORCE_PASSWORD_LOGIN` | not set | `1` permits password login although `disable_password_login` is on. | No |
| `MIRAMEDIA_UPDATES__DOCKER_SOCKET_PATH` | not set | Legacy. `scripts/startup.sh` uses it for the Docker group. The configuration loader removes the key. | No |

### Concurrency and pools

| Variable | Default | Effect | Example |
|---|---|---|---|
| `MIRAMEDIA_DB_POOL_SIZE` | `20` | Connections in the request pool. | Yes |
| `MIRAMEDIA_DB_MAX_OVERFLOW` | `20` | Extra connections of the request pool. | Yes |
| `MIRAMEDIA_DB_BG_POOL_SIZE` | `10` | Connections in the background pool. | Yes |
| `MIRAMEDIA_DB_BG_MAX_OVERFLOW` | `10` | Extra connections of the background pool. | Yes |
| `MIRAMEDIA_DB_POOL_RECYCLE` | `240` | Seconds until a connection is replaced. | Yes |
| `MIRAMEDIA_THREADPOOL_SIZE` | `200` | Threads for synchronous work. | Yes |
| `MIRAMEDIA_INTERACTIVE_TASK_LIMIT` | `8` | Jobs that run at the same time in the interactive lane. | Yes |
| `MIRAMEDIA_BACKGROUND_TASK_LIMIT` | `2` | Jobs that run at the same time in the background lane. | Yes |
| `MIRAMEDIA_RECEIVER_MAX_TASKS` | not set | Legacy total for both lanes, split 80 to 20. Used only when both lane variables are not set. | Yes |
| `MIRAMEDIA_TORRENT_RPC_CONCURRENCY` | `10` | Parallel calls to a download client. | Yes |
| `MIRAMEDIA_SHA1_CONCURRENCY` | `4` | Parallel SHA1 calculations. | Yes |
| `MIRAMEDIA_MEDIAINFO_CONCURRENCY` | `2` | Parallel media probes. | Yes |
| `MIRAMEDIA_CHROMIUM_CONCURRENCY` | `1` | Parallel Chromium sessions of the bypass. | Yes |
| `MIRAMEDIA_DISK_SCAN_CONCURRENCY` | `8` | Parallel folder scans. | Yes |
| `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY` | `4` | Parallel subtitle scans in a bulk request. | No |
| `MIRAMEDIA_LOG_POOL_SIZE` | `5` | Connections for the activity log writer. | Yes |
| `MIRAMEDIA_LOG_QUEUE_MAX` | `20000` | Log records that can wait for the writer. | Yes |

### Caches, limits, and watchers

| Variable | Default | Effect | Example |
|---|---|---|---|
| `MIRAMEDIA_METADATA_CACHE_TTL_SECONDS` | `86400` | Life of a cached metadata response. | Yes |
| `MIRAMEDIA_METADATA_CACHE_MAXSIZE` | `1024` | Entries in the metadata cache. | Yes |
| `MIRAMEDIA_AUTH_CACHE_TTL_SECONDS` | `30` | Life of a cached user record. | Yes |
| `MIRAMEDIA_AUTH_CACHE_MAXSIZE` | `2048` | Entries in the user cache. | Yes |
| `MIRAMEDIA_NOTIFY_SUPPRESS_SECONDS` | `900` | Time in which a repeated failure notification is not sent again. | Yes |
| `MIRAMEDIA_DISK_SCAN_CACHE_TTL` | `30` | Seconds that a folder scan stays in the cache. | Yes |
| `MIRAMEDIA_INDEXER_FANOUT_LIMIT` | `8` | Parallel indexer requests in one search. | Yes |
| `MIRAMEDIA_INDEXER_FANOUT_TIMEOUT` | `300` | Seconds for one full search. | Yes |
| `MIRAMEDIA_INDEXER_CIRCUIT_FAILURES` | `3` | Failures in sequence until an indexer is paused. | Yes |
| `MIRAMEDIA_INDEXER_CIRCUIT_COOLDOWN_SECONDS` | `300` | Length of that pause. | Yes |
| `MIRAMEDIA_BYPASS_BREAKER_THRESHOLD` | `3` | Failed solves in sequence until the bypass is paused. | Yes |
| `MIRAMEDIA_BYPASS_BREAKER_COOLDOWN` | `600` | Seconds of that pause. | Yes |
| `MIRAMEDIA_BYPASS_MAX_FETCHES` | `25` | Requests that can reuse one solved session. | Yes |
| `MIRAMEDIA_CHROMIUM_NUKE` | not set | `1` permits the bypass to stop all Chromium processes in the container. | Yes |
| `MIRAMEDIA_LIBRARY_WATCHER` | `false` | `true` turns on the watcher that refreshes media state and clears the folder scan cache at an interval. | Yes |
| `MIRAMEDIA_LIBRARY_WATCHER_INTERVAL` | `120` | Seconds between watcher runs. The minimum is 30. | Yes |
| `MIRAMEDIA_VITALS_RATE_LIMIT_PER_MIN` | `60` | Web vitals reports for each client address in one minute. | Yes |
| `MIRAMEDIA_HLS_CACHE` | `/app/images/hls` | Folder of the HLS cache. | Yes |

### Development and frontend build

| Variable | Default | Effect | Example |
|---|---|---|---|
| `MIRAMEDIA_CORS_URLS` | `["http://localhost:5555"]` in `docker-compose.dev.yaml` | The backend does not read it. The development compose file copies it to `MIRAMEDIA_MISC__CORS_URLS`. `web/next.config.ts` reads it for the allowed development origins. | Yes |
| `NEXT_PUBLIC_API_URL` | not set | API base URL for the frontend build. | No |
| `PUBLIC_API_URL` | not set | Legacy name of `NEXT_PUBLIC_API_URL`. | No |
| `INTERNAL_API_URL` | not set | API URL for the Next.js development server. | No |
| `NEXT_PUBLIC_DEV_API_PROXY` | `http://api:8000` | Target of the development API proxy. | No |
| `NEXT_PUBLIC_BASE_PATH`, `NEXT_PUBLIC_VERSION` | calculated | The frontend build sets them. Do not set them. | No |
| `NEXT_PUBLIC_OPENAPI_URL` | not set | OpenAPI file for the API reference page. | No |

Test and tool variables: `MIRAMEDIA_TEST_DATABASE_URL`, `MIRAMEDIA_INTEGRATION_ALLOW_ANY_DATABASE`, `MIRAMEDIA_SMOKE_DATABASE_URL`, `SMOKE_PORT` (43219), `SMOKE_CREDS_FILE`, `PLAYWRIGHT_PORT` (43117), `CI`, `MEASURE_254`, `GITHUB_TOKEN`, `XVFB_SOCKET_DIR`, and `XVFB_READY_TIMEOUT_S` (10). See [quality and release](quality-and-release.md).

`.env.example` also shows the override variables `MIRAMEDIA_DATABASE__HOST`, `MIRAMEDIA_MISC__DEVELOPMENT`, and `MIRAMEDIA_MISC__CORS_URLS` as examples of the nested form.

`docker-compose.synology.yaml` sets lower values for a small NAS: request pool 10 and 5, background pool 5 and 5, 128 threads, lanes 8 and 2, 4 download client calls, 1 SHA1 calculation, 2 media probes, 1 Chromium session, and log pool 3.

## Runtime settings

### Data model

Table `system_config_override` (`miramedia/settings/models.py`):

| Column | Type | Rule |
|---|---|---|
| `id` | integer | Primary key. The check `system_config_override_singleton` permits only the value 1. |
| `overrides` | JSONB | Object with the values that differ from the baseline. |
| `revision` | integer | Not null, default 0. Increases with each saved change. |
| `updated_at` | timestamp with time zone | Time of the last change. |

Migrations: `alembic/versions/3ae9e0afdc49_initial_schema.py` and `alembic/versions/e1f2a3b4c5d6_add_settings_revision.py`.

| ID | Requirement |
|---|---|
| REQ-CFG-040 | The table must have one row or no row. |
| REQ-CFG-041 | Only a value that differs from the baseline must be stored. |
| REQ-CFG-042 | A list must be stored and applied as a whole. Lists are not merged. |
| REQ-CFG-043 | The 16 editable sections must be all root sections except `database` and `viewing_sync`. |
| REQ-CFG-044 | `auth.token_secret` and `auth.admin_emails` must not be editable. An update that contains one of them must give 422, and an import must give 400. A stored override of one of them must have no effect, and the next save must remove it. |

### Read

| ID | Requirement |
|---|---|
| REQ-CFG-045 | `GET /api/v1/system/settings` must return the effective values of the 16 sections, the stored `overrides`, and the baseline as `defaults`. The effective values and the defaults must not contain `auth.token_secret` or `auth.admin_emails`. |
| REQ-CFG-046 | The responses of an update, an import, and a cleared path must return `defaults` as null. |
| REQ-CFG-047 | `GET /api/v1/system/settings/schema` must return a flat list with `path`, `section`, `key`, `label`, `description`, and `type` for each editable key. It must not list `auth.token_secret` or `auth.admin_emails`. |

### Update

| ID | Requirement |
|---|---|
| REQ-CFG-048 | `PUT /api/v1/system/settings` must accept a partial body. Sections and keys that are not in the body must keep their overrides. Exception: a save removes an override that is now equal to the baseline. |
| REQ-CFG-049 | A `null` value in the body must remove the override of that key. |
| REQ-CFG-050 | An unknown section or key, `database`, `viewing_sync`, `auth.token_secret`, `auth.admin_emails`, or an unknown time zone must give 422. |
| REQ-CFG-051 | The merged configuration must pass the validation of the real configuration classes before it is stored. A failure must give 400. |
| REQ-CFG-052 | The save must compare the revision that it read with the stored revision and must write only when they are equal. A difference must give 409 with `Settings revision conflict; retry the mutation`. |
| REQ-CFG-053 | The first save must insert the row in one statement that is safe against a parallel insert. |
| REQ-CFG-054 | The app must prepare the OpenID Connect runtime of the new configuration before the save, without a held lock or database session. |
| REQ-CFG-055 | When the live change fails after the save, the app must write the previous overrides back as a new revision. If another save came first, the app must load the stored state. |
| REQ-CFG-056 | A failure of the live change after the save must give 500 with a fixed message that contains no internal details. A failure to remove stale preferences (REQ-CFG-063) or to calculate the schedules (REQ-CFG-064) must only be logged. |

### Effect of a change

| ID | Requirement |
|---|---|
| REQ-CFG-057 | A saved change must apply to the process that saved it before the response is sent. The section "Keys that need a restart" lists the exceptions. |
| REQ-CFG-058 | The app must publish the event `settings.revision.changed` after each saved change. |
| REQ-CFG-059 | Each other process must load the new overrides when it receives the event. It must also compare its revision with the database every 30 seconds. |
| REQ-CFG-060 | A process must not go back to an older revision. |
| REQ-CFG-061 | A change of the metadata section must clear the metadata caches. |
| REQ-CFG-062 | Each applied change must refresh the session cookie settings and reset the download manager. |
| REQ-CFG-063 | After a save, the app must remove quality and codec preferences of shows and movies that refer to an option that is disabled or no longer exists. |
| REQ-CFG-064 | After a save, the app must calculate the job schedules again (`refresh_dynamic_schedules` in `miramedia/scheduler.py`). A failure must be logged and must not change the response. |
| REQ-CFG-065 | An interval in hours below 1 must run each hour. |

These keys set a job schedule. See [background jobs](background-jobs.md).

- `encode.scan_interval_hours`
- `misc.auto_download_interval_hours`
- `misc.import_sweep_interval_minutes`
- `misc.integrity_check_interval_hours`
- `misc.release_feeds_poll_interval_minutes`
- `subtitles.native.scan_interval_hours`
- `imports.auto_scan_interval_hours`
- `requests.fulfill_interval_hours`
- `updates.check_interval_hours`
- `viewing_sync.poll_interval_minutes` (restart necessary)

### Keys that need a restart

| Keys | Behavior |
|---|---|
| `[database]`, `[viewing_sync]`, `auth.token_secret` | Not editable at run time. Change the file or the environment and restart. |
| All environment variables | Restart. |
| `misc.cors_urls`, `misc.trusted_proxy_hosts`, `misc.metrics_public` | Read when `miramedia/main.py` is imported, before the overrides load. An override has no effect, also not after a restart. Use the file or the environment. |
| `misc.development` | The log level changes only at startup. The update check reads the new value at once. |
| `[cloudflare]` | The bypass object keeps the configuration from its first use. Restart after a change. |
| `[torrents.native]` limits and port, `misc.torrent_directory` for resume data | The native client is made one time in each process. Restart after a change. |
| `updates.cache_ttl_seconds` | Read when the update service is made. Restart after a change. |
| `misc.show_libraries`, `misc.movie_libraries` for the library watcher | The watcher starts only when one of the lists has an entry. It reads them one time. Restart after you add the first entry. |

All other editable keys apply at run time.

### Secrets

| ID | Requirement |
|---|---|
| REQ-CFG-066 | Each stored value of a field named `password`, `api_key`, `api_token`, `client_secret`, `smtp_password`, or `shim_api_key` must be shown as `********` in the effective values, the overrides, and the defaults. The same rule applies to `notifications.pushover.user`, and to `cloudflare.proxy` when the address contains a credential. |
| REQ-CFG-067 | An empty secret must not be masked, so that the page can show that no value is stored. |
| REQ-CFG-068 | A masked value in an update must keep the stored secret. For a secret in a list, REQ-CFG-069 applies. |
| REQ-CFG-069 | A masked secret in a list must be restored from the stored entry with the same `url`. When no stored entry has that address, the masked value must be removed. |
| REQ-CFG-110 | An update must answer 400 with the code `CREDENTIAL_REQUIRED` when it would send a stored secret to another target. This applies when a field of REQ-CFG-085 or `configuration_endpoint` changes, or when the update turns off a transport check of REQ-CFG-101, and the request has no new value for the secret. |
| REQ-CFG-111 | An update with a `revision` that is not the stored revision must answer 409 with the code `SETTINGS_CHANGED` and change nothing. `GET /api/v1/system/settings` returns the revision, and the settings page sends it with each save. |
| REQ-CFG-070 | `auth.token_secret` must not be in a response of the settings API. |

### Export and import

| ID | Requirement |
|---|---|
| REQ-CFG-071 | `GET /api/v1/system/settings/export` must return `schema_version` (1), `exported_at`, and the overrides without `auth.token_secret` and the values that REQ-CFG-066 masks. |
| REQ-CFG-072 | `POST /api/v1/system/settings/import` must accept `overrides` and `mode`. The mode is `merge` (default) or `replace`. |
| REQ-CFG-073 | `merge` must keep the overrides that are not in the file. `replace` must remove them, except the stored secrets of REQ-CFG-074. |
| REQ-CFG-074 | `replace` must keep a stored secret that the file does not contain, because an export does not contain the fields of REQ-CFG-066. A secret in a list stays only when the file has a list entry with the same `url`. |
| REQ-CFG-112 | An import must clear a stored secret when the file changes the target of its connection, as REQ-CFG-110 defines. |
| REQ-CFG-075 | An unknown section in an import must give 400. |

An export contains overrides only. It does not contain the TOML file, the environment, or other database data.

### Reset

| ID | Requirement |
|---|---|
| REQ-CFG-076 | `DELETE /api/v1/system/settings` must remove all overrides and return 204. |
| REQ-CFG-077 | `POST /api/v1/system/settings/override/clear` must remove the override at `path`, a list with one or more names, for example `["misc", "log_retention_days"]`. |
| REQ-CFG-078 | An unknown section, `auth.token_secret`, or `auth.admin_emails` in `path` must give 400. |

### Integration tests

`POST /api/v1/system/settings/integrations/{integration}/test` tests a connection. The body contains `config` with the values from the form.

| Integration | Section |
|---|---|
| `smtp` | `notifications.smtp_config` |
| `qbittorrent` | `torrents.qbittorrent` |
| `transmission` | `torrents.transmission` |
| `sabnzbd` | `torrents.sabnzbd` |
| `tmdb` | `metadata.tmdb` |
| `tvdb` | `metadata.tvdb` |
| `bazarr` | `subtitles.bazarr` |
| `gotify` | `notifications.gotify` |
| `ntfy` | `notifications.ntfy` |
| `pushover` | `notifications.pushover` |
| `seerr` | `requests.seerr` |
| `oidc` | `auth.openid_connect` |

| ID | Requirement |
|---|---|
| REQ-CFG-079 | A test must not store the values. |
| REQ-CFG-080 | A test must return `ok`, `message`, and `latency_ms`. A failed connection must give a result with `ok = false`, not an HTTP error. |
| REQ-CFG-081 | A test must use a timeout of 8 seconds for its network calls. |
| REQ-CFG-082 | The test route must apply a limiter of 5 tests in 60 seconds for each superuser. A test over the limit must give 429. |
| REQ-CFG-083 | An unknown integration must give 404 with the list of known names. |
| REQ-CFG-084 | A masked credential must be replaced with the stored credential for the test. |
| REQ-CFG-085 | A test with a masked credential must be refused when a field in `CONNECTION_IDENTITY_FIELDS` differs from the stored value. The fields are `host`, `port`, `smtp_host`, `smtp_port`, `url`, `base_path`, `path`, and `https_enabled`. An omitted field counts with the default of the test. The rule looks only at the credentials that the test sends. |
| REQ-CFG-086 | The tests of `gotify` and `ntfy` must not check a token and must not send a notification. The `gotify` test passes when `/version` answers 200. The `ntfy` test passes when a HEAD request to the topic URL answers 200 or 405. |
| REQ-CFG-101 | A test must refuse a masked credential when the request turns off a transport check that the stored settings do not turn off. The rule covers `use_tls`, `verify_tls`, and `allow_self_signed` in each integration (`TRANSPORT_SAFE_VALUES` in `miramedia/settings/validation.py`). A missing stored value counts as the safe value. |
| REQ-CFG-104 | The tests of `qbittorrent`, `transmission`, and `sabnzbd` must use the client libraries and the configuration classes of the real clients. A host with a protocol must be accepted when the real client accepts it. |
| REQ-CFG-105 | The tests of `qbittorrent`, `gotify`, `ntfy`, `bazarr`, and `seerr` must not follow a redirect. The message must ask for the final address. |

## API

All routes need a superuser session. No route has a token scope, so API tokens get 403. See [auth](domains/auth.md).

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/system/settings` | Superuser | Effective values, overrides, and defaults. |
| PUT | `/api/v1/system/settings` | Superuser | Partial update. 400, 409, 422, and 500 on failure. |
| DELETE | `/api/v1/system/settings` | Superuser | Removes all overrides. 204. |
| GET | `/api/v1/system/settings/schema` | Superuser | List of editable keys. |
| GET | `/api/v1/system/settings/export` | Superuser | Overrides without the fields of REQ-CFG-066. |
| POST | `/api/v1/system/settings/import` | Superuser | Merges or replaces overrides. |
| POST | `/api/v1/system/settings/override/clear` | Superuser | Removes one override. |
| POST | `/api/v1/system/settings/integrations/{integration}/test` | Superuser | Tests one integration. |

## User interface

The page is `/dashboard/system/settings` (`web/src/app/(dashboard)/dashboard/system/settings/page.tsx`). It has 15 tabs:

| Tab | Content |
|---|---|
| General | General keys of `[misc]`, and `[cloudflare]` |
| Updates | `[updates]` |
| Metadata | `[metadata]` |
| Torrents | `[torrents]`, and the `[misc]` keys for completed and incomplete paths, cleanup after import, automatic download, the import sweep, and the integrity check |
| Indexers | Indexer backends, search timeout, and `misc.indexer_query_result_retention_days` |
| Scores | Quality options, codec options, rules, rule sets, filters for seeders, size, language, and age, and a preview (`web/src/components/system/scoring-preview.tsx`) |
| Subtitles | `[subtitles]` |
| Imports | `[imports]`, and `misc.auto_pick_confidence_threshold` |
| Libraries | Folders, extra libraries, naming, and `[prune]` |
| Playback | `[streams]` and `[playback]` |
| Encodes | `[encode]` |
| Watchlists | `[watchlists]` |
| Requests | `[requests]` |
| Notifications | `[notifications]` |
| Authentication | `[auth]` |

| ID | Requirement |
|---|---|
| REQ-CFG-087 | The selected tab must be in the URL parameter `tab`. The tab General has no parameter. |
| REQ-CFG-088 | The search must start at 2 characters and show no more than 10 keys from the schema. |
| REQ-CFG-089 | A field that supports the badge "overridden" must show it when the key has an override. The badge must show the default value as its tooltip and have a control to reset that key. Many fields do not support the badge. See "Known gaps". |
| REQ-CFG-090 | Each tab with unsaved changes must show a dot. Some `[misc]` keys on the tabs Torrents, Indexers, and Imports show the dot on General. See "Known gaps". The toolbar must show the number of changed tabs next to the Save button. |
| REQ-CFG-091 | Save must send only the sections of the changed tabs. |
| REQ-CFG-092 | Only one settings write can run at a time. While it runs, the form must refuse input and must still permit Tab and Escape. |
| REQ-CFG-093 | A failed save or a failed refresh must keep the unsaved changes. |
| REQ-CFG-094 | The browser must warn when the user closes or reloads the page with unsaved changes. A link to another page of the app gives no warning. A close or a reload while a save runs also gives no warning. |
| REQ-CFG-095 | After a save, the page must refresh the settings, features, prune, and encode data, and the encode part of the diagnostics data. |
| REQ-CFG-096 | A stored secret must show as an empty field with the text "unchanged". The show control must be available only for a value that is not masked (`web/src/lib/secret-mask.ts`, `web/src/components/ui/secret-input.tsx`). The fields for `cloudflare.browser_run.api_token` and `cloudflare.firecrawl.api_key` are exceptions: they hold the mask as their value and have no show control. See "Known gaps". |
| REQ-CFG-106 | "Reset All" must open a confirmation dialog before it removes the overrides. After the reset, the focus must return to the button. |
| REQ-CFG-107 | The fields for the log retention and the notification retention must accept 0 as the lowest value, show a stored 0, and say that 0 keeps all rows. |

These editable keys have no control on the page. Use the API, the file, or the environment.

- `auth.allow_registration`, `auth.cookie_secure`
- `misc.trusted_proxy_hosts`, `misc.metrics_public`, `misc.csp_enabled`, `misc.csp_enforce`
- `misc.quality_upgrades`, `misc.upgrade_until_quality`
- `misc.release_feeds_enabled`, `misc.release_feeds_poll_interval_minutes`, `misc.release_feeds_maxage_days`
- `torrents.sabnzbd.verify_tls`, `torrents.native.listen_port_start`
- `indexers.jackett.indexers`, `indexers.native.disabled_sites`, `indexers.native.custom_torznab_sites`
- `metadata.failure_backoff_hours`
- `updates.request_timeout_seconds`, `updates.image_repository`, `updates.image_tag`

## Development rules

| ID | Requirement |
|---|---|
| REQ-CFG-097 | Development work must not edit `config.toml`. It is the live configuration of the instance. |
| REQ-CFG-098 | Examples of configuration must be in `config.example.toml`. |
| REQ-CFG-099 | Development CORS origins of one machine must be in the ignored `.env` file as `MIRAMEDIA_CORS_URLS`. They must not be in `docker-compose.dev.yaml`. |
| REQ-CFG-100 | `config.toml` and `.env` must not be committed, because they contain secrets. |

## Security

- Protect the configuration folder, the environment, and the database backups, because they can contain secrets.

See [security](security.md).

## Tests

| Topic | Files |
|---|---|
| Effective values and nested overrides | `tests/test_settings_effective_config.py`, `tests/test_settings_nested_overrides.py` |
| Validation and routes | `tests/test_settings_validation.py`, `tests/test_settings_routes.py`, `tests/test_settings_put_authoritative.py` |
| Import | `tests/test_settings_import_contract.py` |
| Compare and swap, parallel changes | `tests/test_settings_repository_cas.py`, `tests/test_settings_mutation_interleaving.py`, `tests/test_settings_mutation_router_detail.py` |
| Reload in other processes | `tests/test_settings_revision_reload.py`, `tests/test_settings_subscriber_reconcile.py`, `tests/test_scheduler_entrypoint_settings.py` |
| Secrets | `tests/test_settings_secret_masking.py`, `tests/test_settings_token_secret_api.py`, `tests/test_auth_token_secret.py` |
| Login changes at run time | `tests/test_auth_settings_hot_reload.py` |
| Schedules | `tests/integration/test_refresh_dynamic_schedules.py` |
| Legacy keys | `tests/test_legacy_settings_normalization.py`, `tests/test_updates_legacy_config.py` |
| Section rules | `tests/test_encode_config.py`, `tests/test_prune_config.py` |
| Example file and documentation | `tests/test_config_example_drift.py`, `tests/test_environment_documentation.py` |
| Settings page | `web/src/app/(dashboard)/dashboard/system/settings/settings-editor.test.ts`, `web/src/app/(dashboard)/dashboard/system/settings/settings-import.test.tsx`, `web/src/app/(dashboard)/dashboard/system/settings/settings-pending.test.tsx`, `web/src/app/(dashboard)/dashboard/system/settings/settings-read-state.test.ts`, `web/src/app/(dashboard)/dashboard/system/settings/settings-reset.test.tsx`, `web/e2e/settings.spec.ts` |
| Secret fields | `web/src/lib/secret-mask.test.ts`, `web/src/components/ui/secret-input.test.ts` |

`tests/test_config_example_drift.py` compares only `[misc]` with the example file. `tests/test_environment_documentation.py` checks only four variables.

## Known gaps

Defects:

- `miramedia/main.py`: overrides of `misc.cors_urls`, `misc.trusted_proxy_hosts`, and `misc.metrics_public` are saved but have no effect. The settings page lets the user edit the CORS origins and says that changes apply without a restart.
- `miramedia/cloudflare/bypass.py`: the bypass object keeps the old configuration after a save, until a restart.
- `miramedia/torrents/backends/native.py`: the native client keeps the old port, limits, and resume folder until a restart.
- `miramedia/indexers/config.py`: `indexers.native.disabled_sites` and `indexers.native.custom_torznab_sites` are accepted and documented, but no code uses them. The site list comes from the database.
- `miramedia/torrents/config.py`: the code default `localhost` for `torrents.sabnzbd.host` has no scheme, so the SABnzbd client refuses it.
- `miramedia/settings/validation.py`: a masked secret in a list is restored by index. A list secret that is only in the TOML file is lost, because the restore reads only the stored overrides. The only secret in a list is `api_key` in `indexers.native.custom_torznab_sites`, which no code uses.
- Many numbers have no limits. `misc.log_retention_days = -5`, `imports.auto_import_min_confidence = 5`, and an unknown `cloudflare.solver` are accepted. The settings page sends 0 for an empty number field.
- `misc.timezone` is checked only in `PUT /api/v1/system/settings`. An import accepts an unknown zone.
- An import does not check `schema_version`.
- `miramedia/library_watcher.py`: the watcher stops at startup when no extra library is configured, although the default folders `misc.show_directory` and `misc.movie_directory` exist.
- `scripts/startup.sh` does not use `MIRAMEDIA_CONFIG_FILE`. With that variable, the script prepares a file that the app does not read.
- `web/src/app/(dashboard)/dashboard/system/settings/tabs/`: many fields have no badge "overridden" and no reset control. The tabs Scores, Playback, and Watchlists have none. Authentication, Requests, Metadata, Notifications, Indexers, and Subtitles have them for one or two keys only.
- `web/src/app/(dashboard)/dashboard/system/settings/use-settings-editor.ts` (`settingsTabForPath`): most `[misc]` keys on the tabs Torrents, Indexers, and Imports belong to General. A change to one of these keys shows the dot on General, and the search opens General, which does not have the field.
- The settings page shows "Failed to save settings" and does not show the reason for a 409.
- Most descriptions in the schema response are empty. Only 13 of 280 entries, all in `encode`, have text.
- `miramedia/cloudflare/config.py`: the classes of the `[cloudflare]` sub-tables ignore unknown keys. A wrong key name in `[cloudflare.remote]`, `[cloudflare.byparr]`, `[cloudflare.flaresolverr]`, `[cloudflare.browser_run]`, or `[cloudflare.firecrawl]` gives no error.
- `miramedia/config.py` and the domain configuration classes: these legacy keys are converted in stored overrides only, and in the file they stop the start: `watchlists.continue_watching`, `notifications.enabled`, `torrents.native.download_path`, `indexers.native.cloudflare_solver`, `indexers.native.cloudflare_bypass`, and `timeout_seconds` in `[indexers.prowlarr]`, `[indexers.jackett]`, and `[indexers.native]`.
- `miramedia/config.py`: the class default of `auth` is made at import. The app logs the warning that `auth.token_secret` is not configured at each start, also when the file sets the key.
- `miramedia/startup.py` (`start_persistence`): a stored override that no longer passes validation, for example a key that a new version removed, stops the start. The API is then not available to remove it.
- `web/src/app/(dashboard)/dashboard/system/settings/tabs/general-tab.tsx`: the fields for the Cloudflare API token and the Firecrawl API key do not use the secret field. They hold the mask as text, so a value that the user types after the mask is saved together with the mask.
- `web/src/components/ui/secret-input.tsx`: the text "unchanged" also shows when no secret is stored, so the page does not show the difference.

Conflicts between the docs and the code:

- `web/content/docs/configuration/index.mdx` says that a concurrent edit is rejected and does not silently overwrite. Only a parallel save is refused. A later save from an old browser tab overwrites the newer values.
- `web/content/docs/configuration/index.mdx` says that a save applies immediately, with no restart, and that `auth.token_secret` is the one exception. The section "Keys that need a restart" lists the exceptions.
- The docs say that an override of `auth.token_secret` is ignored. The API refuses it with 422 or 400.
- `.env.example` names the metrics route `/metrics`. The route is `/api/v1/metrics`.
- `web/content/docs/advanced-features/environment-variables.mdx` does not list `MIRAMEDIA_CORS_URLS`, `MIRAMEDIA_FORCE_PASSWORD_LOGIN`, `MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY`, `DATABASE_URL`, or `TZ`.
- `.env.example` does not list the configuration path, `PORT`, `BASE_PATH`, the frontend variables, or the escape hatches.
- The code default port for Jackett is 9696, which is the Prowlarr port. The example file uses 9117.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-CFG-01 | Extend the drift test to all sections of `config.example.toml`, so that a new key cannot be missing from the example file. | Candidate | Plan 566 (local plan) |
| FUT-CFG-02 | Add controls to the settings page for movie quality upgrades. | Planned | Plan 469 (local plan) |
| FUT-CFG-03 | Add controls and a list view for release feeds. | Planned | Plan 471 (local plan) |
| FUT-CFG-04 | Add a settings form and a read-only list for viewing sync, including the user map. The section must become editable at run time. | Planned | Plan 472 (local plan) |
| FUT-CFG-05 | Enforce the Content Security Policy by default. | Planned | Plan 479 (local plan) |
| FUT-CFG-06 | Trust only the local host as a proxy by default. Set the wider range in the Docker example. | Candidate | Plan 480 (local plan) |
| FUT-CFG-07 | Apply the address rules of webhooks to integration tests. Permit LAN addresses for the known self-hosted services. | Candidate | Plan 495 (local plan) |
| FUT-CFG-08 | Add a switch for open registration to the settings page. | Candidate | Plan 515 (local plan) |
| FUT-CFG-09 | Mark the settings routes with a token scope. The scope `settings:write` exists, but no route uses it. | Planned | Plan 516 (local plan) |
| FUT-CFG-10 | Add a configuration section for an outbound webhook provider, with a masked secret. | Planned | Design 239 and Plan 360 (local plans) |
| FUT-CFG-11 | Document and test the recovery of a full instance. The settings export contains overrides only. | Candidate | Plan 366 (local plan) |
| FUT-CFG-13 | Make the keys that are read at import follow the overrides, or remove them from the editable sections. | Proposal | Defect in "Known gaps" |

### Open questions

- When can the conversion of legacy keys be removed? The code has no removal date.
- Should `indexers.native.disabled_sites` and `indexers.native.custom_torznab_sites` control the sites, or be removed?
- Should a key that is read only at startup show "restart necessary" on the settings page?
- Should an unknown key in the TOML file stop the start, or only log a warning?
