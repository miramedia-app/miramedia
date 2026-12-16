# Audited title-gate override design

## Problem

A legitimate title or release group can contain a standalone `cmd` or `apk` token.
The editable scoring rule can be changed, but the download title gate still refuses it.
An override must apply to one explicit superuser download, not disable a safety gate.
This report is a design deliverable. It does not implement an override.

## Current behavior

- `is_malware_release_title` uses a fixed executable-token set and boundary regex
  (`miramedia/torrents/parsing.py:486–519`; `EXECUTABLE_TITLE_TOKENS` is public).
- `_preflight_reject` raises NoVideoFilesError for flagged names; download calls
  this gate for torrent downloads (`miramedia/torrents/service.py:188–189`;
  `miramedia/torrents/screening.py:139–164`).
- The exception returns HTTP 422 and `{detail: message}` with no specific title-gate
  marker (`miramedia/exceptions.py:191–194`). Other safety errors also use 422;
  `unsafe_torrent_title_error_handler` has stable detail text, not an error code
  (`miramedia/exceptions.py:197–202`). Do not identify this gate by status alone.
- The download dialog uses apiErrorDetail for 409, but its general error branch
  displays statusText and an error toast (`web/src/components/download-dialogs/download-media-dialog.tsx:404–414`).
  A title refusal currently loses its useful server detail in that branch.
- Manual SSE search scores and applies option/episode filters; it does not call
  filter_deny_listed (`miramedia/torrents/search_stream.py:133–152`). The ordinary
  manual route calls catalog search services (`miramedia/torrents/router.py:204–224`).
  Automatic acquisition applies filter_deny_listed separately
  (`miramedia/media_service.py:1072,1114,1270`). The manual confirmation is reachable
  when a scoring-rule edit leaves the flagged result visible.
- POST `/api/v1/torrents/download` is superuser-only and declares downloads:write
  (`miramedia/torrents/router.py::download_torrent_unified`). Its request has no title override
  (`miramedia/torrents/schemas.py::UnifiedDownloadRequest`).

## Options

| Option | Advantages | Disadvantages | Effort |
| --- | --- | --- | --- |
| A. Document a fixed gate | No new bypass or code risk | False positives remain unresolvable | Small, docs only |
| B. Per-download allow_flagged_title=false | Explicit intent; audit; preserves content gates | Requires request/signature/error/UI changes and regression tests | Medium |
| C. Configurable TOML token list | Operator can tune tokens | A typo or empty list weakens protection for all acquisition | Medium; not recommended |
| D. Global off switch | Simple switch | Removes the safety boundary everywhere | Small code; unacceptable policy cost |

## Recommendation

**B**, if the maintainer chooses to build an override. Reject C and D.
Do not implement it as part of this design plan. Keep automatic paths at false.
An override skips only the executable-title predicate for the selected download.
Deny-list, metadata inspection, post-add inspection, and completion gates still apply.
Plans 522/523 provide block visibility and removal; plan 537 provides screening notices.
Those features are independent and must not become a general bypass.

## API / data shape for the recommendation

Add `UnifiedDownloadRequest.allow_flagged_title: bool = False`.
Thread keyword-only `allow_flagged_title: bool = False` through download_and_link,
download, and _preflight_reject. Do not thread it through automatic candidate filters.
Take actor identity from the authenticated request dependency, never from a request
body actor field. Pass the actor ID to the approved override audit path.

For this title refusal only, retain HTTP 422 and the existing string detail, and add
`code: "executable_title_flagged"`. Use a dedicated exception/subtype if needed to
distinguish this case from a no-video refusal; do not parse error messages.
The field is additive. The UI must require this exact code before offering a bypass.
Do not change all other 422 responses. Run `make openapi` after the API change and
include the explicit 422 response contract in the build plan.

Audit line, once an explicit flagged-title override is accepted:
`Title gate override user_id=%s title=%r info_hash=%s` at warning level.
Use the existing safe hash resolver; do not include download/magnet URLs or keys.
Record intent even if a later content gate refuses the release.

## UI sketch

In download-media-dialog.tsx, decode the error via apiErrorDetail(error, fallback).
On the exact executable_title_flagged marker, show a confirmation:
“This release name looks like an executable payload. Download anyway?”
Only its explicit confirm button resends the same selection with the flag true.
Cancel leaves the dialog open and does not submit. Clear override state when the
selection changes or the dialog closes. Disable duplicate submission while pending.
No bypass button appears for another 422, authorization failure, or content refusal.
Keep existing desktop class strings; mobile changes are additive `max-lg:` only.

## Audit trail

Warning log is mandatory; no new table. If plan 537 is present, its torrent.screened
event can carry `reason="title_override"` after consumers are checked. That event
usually describes a removed download: an override must also carry an explicit
outcome/action, so consumers must not present it as “blocked and deleted”. If the
event shape cannot express that safely, use log-only for this slice.
No external notification is required for each override. Do not expose credentials.

## Open questions

- Automatic scheduler/feed overrides? Recommended: never. Observe-only feed policy
  remains fixed and automatic acquisition passes the default false.
- Override filter_deny_listed too? Recommended: no. The manual search path is separate.
- Exempt overridden downloads from content checks? Recommended: no, without exception.
- Need a scoring-rule edit for visibility? Recommended: document how to remove or
  adjust the editable “Reject executable payloads” rule, search again, and confirm
  only one result. An unblock alone does not override its title gate.
- Allow a downloads:write token to override? Recommended: only if its owner also
  satisfies current_superuser; preserve both checks and test non-superuser denial.
- Emit the existing screened event for overrides? Recommended: log-only until the
  event can distinguish an allowed attempt from an eviction without misleading users.

## Build plan outline

1. Add the request default and explicit refusal marker in torrents/schemas.py and
   exceptions.py; test default false and exact 422 code without a live database.
2. Thread only manual-download keywords through router/service/screening and tests;
   use tests/conftest.py override_dependency for authenticated router cases.
3. Test default refusal, explicit superuser acceptance, non-superuser denial, and
   independent deny-list/content refusals after an override.
4. Add the safe actor/title/hash warning; test emitted content and absence of URLs.
5. Run make openapi and verify generated request and 422 response types.
6. Add confirmation state to download-media-dialog.tsx and apiErrorDetail handling;
   verify cancel, one-confirm submit, selection reset, and unrelated-error handling
   in a running mocked app, not markup-only tests.
7. Add brief decoy-protection docs and run narrow backend/frontend checks.
8. Run a manual authenticated smoke check via the Jean Run URL; confirm log evidence,
   no automatic bypass, and unchanged post-add/completion rejection.
