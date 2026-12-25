# Per-mirror health design

## Problem & non-goals

Success preference exists, but failed mirrors have no shared health record or operator view.
Reduce repeated failed attempts by reordering mirrors, **never by skipping them**.
Do not discover third-party mirrors, disable DB mirror entries automatically, or add alerts.
This deliverable is design only. The optional slice was skipped to keep the concurrent
524/544/546 implementation and the health proposal separate.

## Findings

MirrorPreference stores only a preferred origin under a lock and returns every mirror
(`miramedia/indexers/mirrors.py::MirrorPreference`). BaseSite owns an instance-local preference
(`miramedia/indexers/sites/base.py::_get_mirror_pref`). Site create/update/delete invalidate
the cached native backend (`miramedia/indexers/repository.py::create_site/update_site/delete_site`), so later
instances lose preference; restart also loses it.

The shared loop covers bittorrented, eztv, limetorrents, nyaa, thepiratebay, and
torrentdownloads. EXT, YTS, and 1337x have bespoke loops. See coverage below.
The native backend runs site work in a thread pool and records site successes via
an async loop bridge (`miramedia/indexers/backends/native.py::_search_parallel/_record_successes_threadsafe`).

Plain HTTP default timeout is 120 s (`sites/base.py::BaseSite.__init__`). There is one retry
(`http_retry.py:28`), with base delay 0.5 s and cap 2 s (`http_retry.py:29–30`).
Nominal dead-origin timeout cost: 120 × 2 + 0.5 = **240.5 s**. A retryable response
with Retry-After can add up to 30 s (`http_retry.py:34`), giving **270 s** nominal.
The default shared deadline is 300 s (`http_retry.py::indexer_fanout_deadline_seconds`).
Plan 544 is implemented: the shared mirror loop divides the remaining budget among
remaining mirrors, with a 5 s floor capped by the whole-search deadline. Retry waits
and plain HTTP timeouts clamp to that attempt deadline. The isolated formulas above
are therefore not the cost of every mirror in a multi-mirror search. Plan 546 also
threads one budget through EXT search and detail requests.
These are timeout-budget formulas, not a measured or guaranteed wall-clock bound:
HTTP timeouts can be phase/read based, and a running worker is not forcibly stopped.

Cloudflare first uses curl_cffi with self.timeout (`sites/base.py::_fetch_via_cloudflare_session`), then browser
fetch without that timeout (`sites/base.py::_fetch`). Default phase budgets are
launch 240 + page load 150 + challenge wait 10 + solve 180 = **580 s**
(`miramedia/cloudflare/config.py:120,126,130,137,158–168`). Nominal sequential cost
is 120 + 580 = **700 s**, before queue contention or backend-specific behavior.
Cloudflare owns this timing; a plain-HTTP shared deadline does not bound its browser
solve. The report does not claim an empirical 700 s hard wall-clock maximum.

Health fields today belong to sites, not mirror entries
(`indexers/models.py:54–77`, `indexers/schemas.py:224–244`). The URL dialog shows
Built-in and Active pills (`web/src/components/providers/manage-urls-dialog.tsx:108–113`).
The process-global backend breaker is separate: default 3 failures and 300 s cooldown
(`indexers/service.py:24–28,137–163`). It may skip a backend. Mirror ordering may not.

## Decision 1 — where health state lives

Option A: process-global in-memory registry in indexers/mirrors.py, keyed by
`(site_name, origin)`. Store consecutive_failures, last_failure_at, last_success_at,
and last_error (exception **class name only**, never its potentially secret message).
State survives site-cache rebuilds but not a process restart; no migration.

Option B: health inside each JSONB mirror entry. It survives restarts, but each
search failure needs a DB write from a worker thread. A naive update_site write also
invalidates all cached site instances; the existing success bridge shows this cost.

**Recommended: A.** It removes hot-path DB writes and has an explicit, small lifetime.
The registry is an optimization; losing it does not change search correctness.
Process-local means each server worker can show different state; document that limit.

## Decision 2 — what a failure does to ordering

**Recommended:** after N=3 consecutive failures, move that origin behind healthy
origins until 300 s since its last failure or a success. Use plain constants 3/300,
not new environment variables. Start with normal last-success preference order and
stable-partition it. Return every configured mirror exactly once. If all are in
cooldown, return the normal order unchanged. Success clears only that origin's count.
Keep wall-clock UTC datetimes for display and monotonic timestamps for elapsed time.

## Decision 3 — read API shape

**Recommended:** superuser-only read endpoint `GET /api/v1/indexers/mirror-health`.
Return a list of `{site_name, url, consecutive_failures, deprioritized,
last_failure_at, last_success_at, last_error}`; timestamps are UTC ISO strings or null.
An untouched registry returns an empty list. Filter out unconfigured sites/origins.
No credentials, exception messages, query strings, or URL userinfo may appear.
Use one request for the entire settings page, not sites/{id}/status: the key is
site name/origin, not a DB ID. Keep it in the indexers domain; Diagnostics can consume
the same API later. Use the current read-token policy explicitly and run make openapi.

## Decision 4 — UI

**Recommended:** one additional StatusPill per row in manage-urls-dialog.tsx when
consecutive_failures is positive: “Failing ×N”; destructive once deprioritized.
Its title contains the last failure time. Fetch via TanStack Query and a dedicated
query key. Keep existing desktop classes; mobile additions use max-lg: only.
No new page. Distinguish no observation from healthy; absent registry data is not proof
of success. Show a small process-local/reset-on-restart limitation in help text.

## Decision 5 — logging

**Recommended:** retain debug per attempt; emit one warning when the count crosses
3, following the backend warning pattern (`indexers/service.py:157–163`). A later
success resets the crossing state. Log safe site/origin and exception class only.
Never include the original exception text, query URL, or credential-bearing URL.

## Coverage plan for the bespoke loops

References use live locations after plans 544–547 and 550–551.

| Site | Loop | Record failure | Special rule |
| --- | --- | --- | --- |
| Shared BaseSite | sites/base.py:226–285 (`_fetch_over_mirrors`) | In per-origin except, before continue | All listed shared sites; shared deadline exhaustion is not an origin health failure |
| EXT | sites/ext.py:304–361 (`_fetch_search_page`) | On each real origin attempt failure or unusable result | Record actual requested origin; maintain first-party redirect policy |
| YTS | sites/yts.py:69–113 (`_try_mirror` and mirror loop) | When _try_mirror returns unsuccessful | Preserve its origin result and JSON API behavior |
| 1337x search | sites/x1337.py:321–389 (`_fetch_search_page`) | On failed request and unusable challenge result | Off-list redirect handling stays unchanged |
| 1337x trending | sites/x1337.py:468–515 (`_search_trending`) | On failed request before advancing | Both 1337x loops need coverage |
| TorrentDownloads detail | sites/torrentdownloads.py:131–159 (`_fetch_detail`) | Record actual request result | ordered()[0] chooses the detail origin; it is not a failover loop |

The slice in the original plan covers only BaseSite. A production follow-up must
wire every real mirror attempt consistently. Do not count cancellation or an already
exhausted whole-search deadline as evidence that an unattempted mirror is unhealthy.

## Thread-safety

**Recommended:** one threading.Lock protects registry entries and snapshot copies.
Do no network, DB, logging, or awaiting under the lock. Search threads update entries;
API handlers copy a snapshot and serialize outside the lock. Keep bounded state by
pruning stale/unconfigured keys when the configured site snapshot changes.
Do not derive health by parsing logs. Registry and Prometheus counters (plan 554)
are independent; avoid high-cardinality origin labels in Prometheus.

## Open questions

- Cloudflare challenge with empty bypass? Recommended: count a real attempted origin
  failure, with a distinct class/category for blocked versus transport failures.
- Success on B clears A? Recommended: no.
- Site connectivity test updates registry? Recommended: not in v1; its client path differs.
- Remove deleted origins? Recommended: filter on read; prune on configuration snapshots.
- Change backend breaker? Recommended: no; only the mirror level preserves every origin.
- Persist or aggregate workers? Recommended: no in v1; expose the local-state limit clearly.
- Is a 300 s HTTP deadline enough for Cloudflare? Recommended: no timing redesign here;
  collect solver evidence in a separate task if necessary.

## Build plan outline

1. Registry, monotonic cooldown, and all mirror attempt hooks; DB-free concurrency,
   clock, reset, unknown-origin, deadline-exhaustion, and ordering tests (≤ M).
2. Read endpoint with auth/scope and redaction checks, using override_dependency
   from tests/conftest.py; generated OpenAPI and types (≤ M).
3. Additive URL-dialog pill, query wiring, and running-app desktop/mobile verification
   (≤ M). Test business-state helpers in Vitest, not static pill markup.

## Test strategy

All default tests remain DB-free. Patch/inject monotonic time; never sleep.
Prove exact all-mirror membership, stable order below threshold, primary moved at
threshold, success reset, cooldown expiry, all-failing fallback, and unknown-origin
no-op. A two-thread hammer must produce the exact expected count. Test copied snapshots
under concurrent mutation. Router tests prove superuser/scope checks and safe responses.
UI smoke checks distinguish failing, untouched, reset, and removed origins.
No optional code slice or product tests were run for this documentation-only report.
