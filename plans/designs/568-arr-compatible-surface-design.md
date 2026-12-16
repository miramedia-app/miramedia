# Arr-compatible integration surface

## Summary and recommendation

**Document after auth change**, and only after one real client passes a manual test.
Keep the Bazarr shim and its key contract unchanged.
Do not describe the shim as a full Sonarr or Radarr replacement.
This plan adds no product code or new consumer support.

## Current surface

All routes below are GET. Prefixes are `/sonarr/api/v3` and `/radarr/api/v3`.
Only status and quality-profile routes also exist under the legacy `/api` prefixes.
The four routers mount at site root, not under `/api/v1`
(`miramedia/main.py:497–500`). They are hidden from OpenAPI.

| Shim | Route | Accepted parameters | Payload |
| --- | --- | --- | --- |
| Sonarr | `/system/status` (v3 and legacy) | none | Constant version `4.0.0.0`, appName Sonarr, instanceName MiraMedia |
| Sonarr | `/series` | none; no pagination | Real full library; stable integer IDs |
| Sonarr | `/series/{series_id}` | integer path ID | Real series; unknown ID is 404 |
| Sonarr | `/episode` | required `seriesId`; optional `includeEpisodeFile=false` | Real episodes for one series |
| Sonarr | `/episode/{episode_id}` | integer path ID; optional `includeEpisodeFile=false` | Real episode; unknown ID is 404 |
| Sonarr | `/episodeFile` | required `seriesId` | Imported files with a resolved path and positive size |
| Sonarr | `/episodeFile/{episode_file_id}` | integer path ID | Resolved imported file; absent/unservable file is 404 |
| Sonarr | `/rootfolder` | none | Configured show-library roots |
| Sonarr | `/tag` | none | Constant empty list |
| Sonarr | `/history` | required `eventType`, `episodeId` | Constant empty list; no paging |
| Sonarr | `/qualityprofile` (v3 and legacy) | none | One constant MiraMedia profile; upgradeAllowed false; empty items |
| Radarr | `/system/status` (v3 and legacy) | none | Constant version `5.0.0.0`, appName Radarr, instanceName MiraMedia |
| Radarr | `/movie` | none; no pagination | Real full library; stable integer IDs; primary file when servable |
| Radarr | `/movie/{movie_id}` | integer path ID | Real movie; unknown ID is 404 |
| Radarr | `/rootfolder` | none | Configured movie-library roots |
| Radarr | `/tag` | none | Constant empty list |
| Radarr | `/history` | none | Constant empty list; no paging |
| Radarr | `/qualityprofile` (v3 and legacy) | none | Same constant profile |

Sources: `miramedia/subtitles/arr_shim/sonarr.py:42–131` (13 decorators),
`radarr.py:42–89` (9 decorators), and `common.py:72–77` (empty tags/history).
Catch-all paths return JSON 404; trailing slashes redirect with 307
(`fallback.py:24–45`). No unsupported write endpoint succeeds.
IDs come from the unique entity-type/UUID map (`miramedia/subtitles/arr_ids.py:17–27`).

Series fields include id, title, sortTitle, path, tvdbId, imdbId, year, ended,
lastAired, overview, images, alternateTitles, tags, seriesType, monitored,
qualityProfileId, languageProfileId, and originalLanguage
(`sonarr_schemas.py:113–140`). Images, alternateTitles, and tags are empty;
seriesType and profile IDs are constants. tvdbId is zero for non-TVDB records.
No statistics, sizeOnDisk, or added field is supplied.

Episode fields include id, seriesId, title, seasonNumber, episodeNumber,
absoluteEpisodeNumber, monitored, hasFile, episodeFileId, and tvdbId;
absoluteEpisodeNumber is null and tvdbId is zero. Nested episodeFile is optional
(`sonarr_schemas.py:171–216`). File fields include id, path, size, sceneName,
language/languages, quality, and mediaInfo (`sonarr_schemas.py:143–168`).
SceneName is null; audio language is a fixed English fallback, not a measured value.

Movie fields include id, title, sortTitle, overview, year, tmdbId, imdbId,
monitored, tags, alternateTitles, images, qualityProfileId, originalLanguage,
path, hasFile, movieFileId, and an optional movieFile
(`radarr_schemas.py:101–153`). tmdbId is zero for non-TMDB records;
tags, alternateTitles, and images are empty. No statistics, sizeOnDisk, or added.
Movie files have id, path, size, sceneName, languages, quality, and mediaInfo
(`radarr_schemas.py:77–98`); sceneName is null and audio metadata has placeholders.
Monitored is the inverse of the local skipped flag, not a separate arr policy.

## Candidate clients

No current-version client compatibility is claimed. Verify each client in isolation.

| Client | Intended use | Endpoints it calls | Key transport | Verdict |
| --- | --- | --- | --- | --- |
| Homepage Sonarr/Radarr widgets | Dashboard counts | maintainer to verify: configure URL ending in `/sonarr` or `/radarr`, then collect shim access-log 404s while viewing every widget field | maintainer to verify current widget request headers | Do not advertise support before test; counts may need missing APIs |
| Notifiarr | Dashboard/integration status | maintainer to verify: disable all write actions, connect a test instance, collect every shim path and method | maintainer to verify current client settings | No support promise; reject any required write operation |
| Kometa | Library collections and arr integration | maintainer to verify: use a non-production client with arr additions disabled; collect path/method calls | maintainer to verify current arr connector | Arr integration commonly writes; that use is outside policy |
| Bazarr | Subtitle sync | Current shim endpoints above; validate against the installed Bazarr version | Query-string API key; header accepted by shim | Existing supported purpose; keep its credential contract |

Unverified-against-current-version hints only: dashboard widgets can require queue,
wanted/missing, and calendar data. Kometa arr integration can add media or tags.
These are not sourced endpoint inventories and are not acceptance evidence.

## Endpoint gap list

Confirm actual requests before implementing any gap.

| Candidate gap | Classification | Constraint |
| --- | --- | --- |
| GET queue | cheap | Translate real local download state; do not pretend it is an arr queue |
| GET wanted/missing | cheap | Requires an explicit local missing/skipped mapping and paging contract |
| GET calendar | cheap | Existing episode air dates can supply a bounded read-only view |
| Additional tag/history reads | fake-able | An empty list is honest only for data the shim does not track; do not hide real local activity behind fabricated history |
| Add/update media, tags, commands, grab, delete, replacement | conflicts with policy | Observe-only feeds and retain-all upgrades remain fixed; no write-capable arr surface |

## Auth story

Keep Bazarr's shared-key path exactly as it is. Do not give that key to new clients.
Today `require_shim_api_key` accepts the configured key from `?apikey=` or `X-Api-Key`,
uses a byte-wise constant-time comparison, and rate-limits failed comparisons
(`miramedia/subtitles/arr_shim/auth.py:19–44`). An empty configured key yields 401.
It does not accept scoped personal tokens.

New documented consumers need a per-client credential in a header. Arr clients
usually use X-Api-Key or query keys; verify the client before promising support.
Personal `mm_` tokens are classified only as Authorization Bearer credentials
(`miramedia/auth/token_scopes.py:50–60`). The simplest future extension is to
accept a personal token in **X-Api-Key only**, requiring existing `library:read`.
Never accept personal tokens in query parameters. No new scope or table is needed.

Cost: reuse token lookup, active-user, expiry, revocation, and last-used semantics
from `DatabaseTokenStrategy.read_token` (`miramedia/auth/api_tokens.py:103–174`).
It opens a DB session. Direct reuse requires care: it invokes route-scope enforcement,
while shim handlers currently have no token-scope metadata. A follow-up must declare
the read scope and bind token state, not bypass the default-deny enforcement.
Check key-precedence behavior, empty Bazarr-key handling, rate limiting (plan 163),
and log redaction (plan 494) before code. Do not weaken Bazarr query authentication.

## Package location

Do not move `subtitles/arr_shim` now. A move adds risk without a behavior gain.
A second real, tested consumer can justify a later integration-domain package.

## Open questions

- Is there a concrete user for another client? Recommended: require one request
  and a current-version compatibility report before adding support.
- Keep appName Sonarr/Radarr? Recommended: yes for Bazarr compatibility; test
  other clients' version branches before changing or documenting that claim.
- Show the shim in OpenAPI? Recommended: no; keep the first-party API distinct.
- Is unpaged full-library polling acceptable? Recommended: not for large-library
  dashboards. Measure payload size and query work before supporting frequent polling.
- Add missing endpoints now? Recommended: only after a real client supplies evidence,
  and only with truthful read-only mappings.

## Compatibility test checklist

1. Record client version, enabled features, test URL, and local library size.
2. Use an isolated test deployment. Keep Bazarr on its existing key. For new clients,
   wait for the scoped-header auth change; do not distribute the Bazarr key.
3. Configure URL and credential without placing the secret in screenshots or reports.
4. Exercise every claimed read feature. Record path, method, status, and feature result.
5. Collect JSON 404s from the shim catch-all; verify there is no successful SPA HTML.
6. Record pass/fail per feature. Treat any required write API as unsupported.
7. Check auth denial, token expiry/revocation, and missing-scope behavior after auth work.
8. Check MiraMedia logs locally for the credential without printing it. Confirm no match.
9. Keep the result with the client version; repeat before adding public support claims.

## Decision and next plans

Proceed only after one read-only client has evidence of compatibility.
At most two follow-ups: (1) accept scoped personal tokens in the shim X-Api-Key
header with library:read and complete auth regression tests; (2) document the tested
client as a read-only source, including its measured limitations and polling budget.
This report does not authorize either follow-up or claim a compatibility test passed.
