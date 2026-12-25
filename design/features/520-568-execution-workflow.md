# Plans 520–568 execution workflow and review

## Scope and model roles

Deliver the 48 existing plans in this range. Plan 533 was rejected and has no
implementation plan. Keep design and investigation outputs within their stated
scope. Do not turn a design recommendation into an unapproved product feature.

The main session owns specifications, dependency order, review, merge decisions,
and final verification. Jean creates each worktree and implementation session.
Backend workers use **Codex `gpt-6-luna`, High**. The available model list did not
contain the requested `gpt-6.1-luna` ID; the actual selected ID is recorded here.
Frontend workers use **Codex `gpt-6.1-sol`, High**. Main does not delegate review
approval to a worker report.

Continue in local `main`. No push, PR, release, history rewrite, live config edit,
or live database operation is part of this workflow.

## Parallel groups and dependency order

| Group | Ordered plans | Isolation and merge rule |
| --- | --- | --- |
| Screening | 520 → 529 → 535; then 530 → 534 → 537 → 539 → 538 | Extract the screening mixin last; review destructive gates and DB-session release |
| Native storage | 526 → 531 → 542 → 540 → 541 | Check handle-owned paths and protected trees; 541 is an investigation |
| Indexers | 524 → 548 → 544 → 545 → 546 → 547 → 549 → 550 → 551 | One worker owns mirror, scraper, logging, and utility changes |
| Data/API | 521 → 560 → 532 → 522 → 543 | Disposable PostgreSQL for opt-in integration; default suite stays DB-free |
| CI/docs | 563 → 562 → 564 → 565 → 528 → 566 → 561 | Independent workflow/config-example/docs work; actionlint and manifest argument check |
| Playback/hooks | 525 → 557 → 558 → 559 | Real media plus state tests; preserve cancellation and progress-write order |
| Settings | 527 → 555 → 556 | After 524 for native URL validation; separate pure staging and scoring logic |
| Diagnostics | 567 Part A; then 523 → 567 Part B | Backend and generated types first; separate blocked/ignored panels |
| Service/metrics | 552; then 554 | Metrics use final screening locations; closed labels and thread-safe first registration |
| Main designs | 536, 553, 568 | Read live code after related changes; no product code |

Independent groups run together. Shared-file changes stay sequential within their
worktree. Generated API files are regenerated after integration, never merged by
hand. Metrics and indexer edits were merged additively and then checked together.

## Worker specification and control loop

1. Read `CLAUDE.md`, applicable `AGENTS.md`, lessons, and the full assigned plan.
   State the approach before implementation. Compare plan facts with live code.
2. Confirm Jean worktree creation has finished. Check HEAD: creation from `main`
   can start at `origin/main`; fast-forward the idle branch to current local main.
   Copy ignored plans without creating a nested `plans/plans` directory.
3. Set the Jean session backend, model, High effort, and execution mode explicitly.
   Send a bounded specification with files, behavior, safety rules, checks, and
   report path. Do not create more workers or merge from an implementation worker.
4. Use current official docs after public search for external API work. Keep
   `uv run --python 3.13`; never read/edit `config.toml`. API shapes require
   `make openapi`. Do not add dependencies or abstractions without need.
5. Use failing regressions for logic, state, persistence, parsing, and bugs.
   Do not add static-text, CSS, markup, snapshot, or mock-call-only tests.
   Run narrow checks per task. Main owns the final broad gate.
6. Poll Jean until idle. Read the report and the actual diff. Compare behavior,
   scope, failure cases, types, formatting, and plan criteria. Send clear review
   corrections only after the worker is idle. Do not equate a report with approval.
7. Merge the reviewed branch into local main. Check any merge result. Copy local
   evidence before deleting the Jean worktree. Confirm branch/worktree removal;
   Jean's `started=true` response is not proof of completed deletion.
8. Before live checks, call Jean `get_run_environments`. Use the returned server.
   If none exists, use the documented Playwright command once, not a guessed port
   or a second server. One worker owns that server and stops only its own processes.
9. Preserve failure evidence. Distinguish a fixture/selector fault from a product
   defect. Return a reproduced defect with a narrow correction specification.
   Respect intentional shared-name and full-clear scoring behavior from plan 527.

## Review corrections beyond the first worker reports

- Preserve legacy Torznab credential/path/query case; reject invalid native ports.
- Treat HTTPS default port 443 as the same origin as no port; retain other ports
  and IPv6 brackets. Reject changed hosts, schemes, and ports.
- Release DB sessions before both batch and single-item filesystem resolution.
- Exercise real non-superuser authorization rather than a stub that simply returns 403.
- Bound metric outcome/gate labels and protect lazy registration from thread races.
- Keep credentials out of URL paths, debug document dumps, and exception tracebacks.
- Return zero for non-finite/overflowing scraped sizes, without changing valid sizes.
- Start valid MKV remux from the first keyframe when it begins after zero.
- Seek the video element at metadata time on each replacement/resume pipeline.
- Format the final screening regression files after extraction.

## Verification record

- Backend final default suite: **3,197 passed, 44 deselected**; no live PostgreSQL.
- Frontend final unit suite: **589 passed in 59 files**.
- Backend/frontend types, lint, formatting, and migration-head audit passed.
  Initial `make check` stopped on three test-format defects. These were corrected;
  the remaining gate targets passed. The unchanged passing lint check was not repeated.
- Final `make openapi` passed with no generated artifact drift.
- Final `make frontend-build` passed: the static production export generated 84
  pages after the visual fixes. All implementation worktrees and branches were
  removed through Jean; only local main remains. No push or release occurred.
- actionlint passed for CI, reusable gates, and release workflows. The release
  manifest argument smoke confirmed the exact image tags/digest argument list.
- New populated migration cases: **3 passed** on disposable PostgreSQL 17.
  Deny-list repository cases: **6 passed, 1 expected xfail** for a legacy uppercase
  row. Only the temporary no-mount container was removed after those checks.
- Real-media browser checks used **http://localhost:43117/dashboard/**, generated
  MP4/MKV bytes, range responses, and stateful API fixtures. Native MP4, forced
  remux, video-only MIME, unsupported codec, early close/reopen, sourceopen timeout,
  fatal append, and final PUT-before-continue-refresh passed. The original MKV's
  positive first timestamp and resume-at-20 failures were reproduced, corrected,
  and retested with advancing video/audio and no loading overlay.
- Combined desktop/390px browser functional checks: **20 passed**. Default-port
  normalization also passed. Agent Browser visual inspection found blank mobile
  diagnostic actions and clipped mirror controls. Both were corrected. Six
  focused diagnostic checks and six mirror checks passed across desktop, 390px
  mobile, and a 1440px coarse-pointer layout. All-width containment then passed
  six extreme-URL checks plus two standard desktop checks; four standard desktop
  screenshot comparisons had zero changed pixels. Agent Browser images confirm
  visible actions and all controls inside the drawer/dialog.

Tests were skipped for design/copy/config-text-only edits. No claims are made about
physical iOS, remote GitHub Actions/cache/Dependabot execution, or real-client arr
compatibility. Those need the respective device or published deployment.

## Design and investigation outputs

- [536 title-gate override](536-title-gate-override-design.md): recommend a
  separately audited, explicit per-download override; no bypass implemented.
- [541 native move failure](541-native-move-failure-findings.md): libtorrent creates
  missing destination parents. Persistent asynchronous move failure remains a
  documented follow-up; this investigation does not add a speculative fix.
- [553 mirror health](553-per-mirror-health-design.md): process-local health,
  reorder but never skip mirrors; no optional product slice implemented.
- [568 arr surface](568-arr-compatible-surface-design.md): document only after
  scoped-header auth and one real-client compatibility check; Bazarr auth unchanged.

## Local evidence and repeat checks

Ignored `.ai/reports/` contains the reviewed worker reports. `.ai/todo.md` and
`.ai/orchestration-520-568.json` hold local task/session progress and are not tracked.
Temporary `/tmp/miramedia-player-smoke/`, `/tmp/miramedia-combined-smoke/`, and
`/tmp/miramedia-mobile-fix/` contain
media manifests, traces, screenshots, harnesses, failures, and corrected results.
These temporary paths are local evidence, not permanent CI artifacts.

- Run `make check` for the standard local gate.
- Run `make openapi && git diff --exit-code -- web/public/openapi.json web/src/lib/api/api.d.ts`.
- Run `make frontend-build` for the static production export.
- For live checks, query Jean Run environments first. The fallback used here is
  `cd web && pnpm exec next dev --port 43117`, base URL `http://localhost:43117`.
  Inspect System → Diagnostics blocked/ignored actions, System → Indexers mirror
  staging/save/reopen, Settings → Scores name links, and Continue Watching resume.
