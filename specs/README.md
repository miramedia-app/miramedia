# MiraMedia specifications

This folder states what MiraMedia does now and where it goes next. A maintainer or a coding agent can implement, review, or change a feature from these files without a new scan of the repository.

| | |
|---|---|
| Baseline | Version 1.2.0, branch `main` at commit `0933aa11`, plus the uncommitted import changes and defect fixes that were in the working tree on 2026-12-25 |
| Source of truth | The code. Where the documentation site or the README says something different, the spec states what the code does and records the conflict. |
| Check | `python3 specs/check_specs.py` |

## Where to start

- To learn the product, read [product](product.md), then [architecture](architecture.md).
- To change a feature, read the domain spec that owns the module. The ownership tables below name the owner of each module.
- To plan work, read [roadmap](roadmap.md). It groups all future items, lists the decisions that the owner must make, and gives the defect backlog.

## Cross-cutting specs

| File | ID prefix | Content |
|---|---|---|
| [product.md](product.md) | PROD | What MiraMedia is, users and roles, the capability map, the main user journeys, product principles, non-goals, release history, glossary |
| [roadmap.md](roadmap.md) | ROAD | Themes, the status of each design plan, the owner decision register, the defect backlog, proposed horizons, the index of all future items |
| [architecture.md](architecture.md) | ARCH | Processes and containers, the module map, layering, the request lifecycle, owned work and cancellation, startup and shutdown, deployment |
| [data-model.md](data-model.md) | DATA | The persistence stack, all 47 tables with keys, relations, and columns, entity relation diagrams, migrations |
| [background-jobs.md](background-jobs.md) | JOB | The DBOS runtime, lanes, the catalog of all scheduled tasks, cron schedules, leadership, worker health, repeat-safety |
| [api.md](api.md) | API | HTTP conventions, access levels, the error model, pagination, OpenAPI and the generated client, all route groups, the core routes |
| [configuration.md](configuration.md) | CFG | Every `config.toml` section and key with its code default, environment variables, runtime settings and their routes |
| [security.md](security.md) | SEC | The trust model, authorization rules, path safety, untrusted content, outbound requests, browser controls, rate limits, secrets, deployment hardening |
| [frontend.md](frontend.md) | FE | The Next.js static export, all 33 routes, the data layer, state rules, shared components, mobile rules, the docs site, frontend tests |
| [quality-and-release.md](quality-and-release.md) | QA | Commands, local gates, the test strategy, static checks, CI workflows, the release process, documentation rules, dependency policy |

## Domain specs

Each domain spec uses the same headings: purpose, scope and ownership, concepts, data model, behavior, API, background tasks, configuration, user interface, failure handling and invariants, security, tests, known gaps, future direction.

| File | ID prefix | Owns |
|---|---|---|
| [domains/library.md](domains/library.md) | LIB | Shows, seasons, episodes, movies, libraries, naming, status and availability, Upcoming |
| [domains/metadata.md](domains/metadata.md) | META | Metadata providers (native, TMDB, TVDB), images, discovery data |
| [domains/indexers.md](domains/indexers.md) | IDX | Search backends, native sites, mirrors, scoring, the Cloudflare bypass |
| [domains/downloads.md](domains/downloads.md) | DL | Download clients, the torrent lifecycle, manual add, automatic download, quality upgrades, release screening, blocks |
| [domains/feeds.md](domains/feeds.md) | FEED | Release feeds (observe-only) |
| [domains/imports.md](domains/imports.md) | IMP | The import pipeline, archives, retry, the recovery dashboard, the library scan |
| [domains/streaming-and-playback.md](domains/streaming-and-playback.md) | PLAY | Browser playback, HLS, playback progress, watch state, continue watching |
| [domains/subtitles.md](domains/subtitles.md) | SUB | Subtitle providers, vendored plugins, the missing-subtitle scan, the Sonarr and Radarr compatible shim for Bazarr |
| [domains/encode.md](domains/encode.md) | ENC | The ffmpeg encode queue, verification, previews |
| [domains/prune.md](domains/prune.md) | PRUNE | Library expiry policy, the preview, file deletion |
| [domains/watchlists.md](domains/watchlists.md) | WL | Private watchlists, Watch Next, the Upcoming view |
| [domains/requests.md](domains/requests.md) | RQ | Media requests, native fulfillment, the Seerr composite |
| [domains/viewing-sync.md](domains/viewing-sync.md) | VS | The Jellyfin viewing-state dry run |
| [domains/notifications-and-events.md](domains/notifications-and-events.md) | NOTIF | In-app notifications, delivery providers, server-sent events |
| [domains/auth.md](domains/auth.md) | AUTH | Accounts, sessions, OpenID Connect, API tokens, roles |
| [domains/system.md](domains/system.md) | SYS | Status and diagnostics, storage health, logs, metrics, update checks |

## Conventions

### Requirements

A requirement states behavior that the code enforces at the baseline. It uses "must". Its ID is `REQ-<PREFIX>-NNN`, in the first column of a table. IDs are unique across all files. Some number ranges have gaps, because a writer grouped the IDs by section.

Quote the ID in a commit, a review, or a test name when a change touches the requirement.

### Future items

A future item has the ID `FUT-<PREFIX>-NN` and one of three status values.

| Status | Meaning |
|---|---|
| Planned | A design exists, and a part of it is in the code or in the working tree. The item is a remaining part of that design. The owner set no date for it. |
| Candidate | A design, a plan, or a recorded idea exists. No part of it is in the code. |
| Proposal | No earlier record exists. A spec writer suggests the item because the code shows a gap. |

No item has a priority, a date, or a version. The owner sets them. Four changes are owner decisions and not future items: downloads from release feeds, writes from viewing sync, deletion of files that a quality upgrade replaces, and a change of the opt-in defaults for encode and prune. The [roadmap](roadmap.md) holds the full decision register.

### Known gaps

Each spec has a "Known gaps" section. It lists limits, conflicts between the documentation and the code, and defects that a reader found in the code. A row that starts with "Not verified" was not confirmed in the code. Most defects come from a reading of the code and were not reproduced in a running app.

The public specs do not list security weaknesses that are not fixed. The maintainer keeps them in a private record. A spec states the security rules that the code enforces. Do not conclude from a spec that the code has no other weakness.

### Sources

- A path in backticks is a file in this repository. The check fails when a cited path does not exist.
- A design or a plan appears as plain text, for example "Design 319 (local plan)". The plans (plans and .ai) and most design documents in `design/features/` are local, and Git ignores them. Each spec states the content of the plan in full.
- The specs do not cite line numbers, because line numbers change.

### Language

The specs use Simplified Technical English: short sentences, active voice, one name for each thing. The [glossary in product.md](product.md) sets the names.

## How the specs were checked

1. **Coverage.** `specs/check_specs.py` builds an inventory from the code: 31 module directories, 34 top-level Python files, 47 tables, 185 OpenAPI paths, 28 scheduled tasks, 63 config sections, 33 frontend routes, 5 workflows, and 9 deployment and build files. Each of the 435 items appears in a spec. The script also checks that each cited path exists, that each link resolves, and that each ID is unique.
2. **Fact check.** Readers who did not write the spec checked each spec against the code, in three passes:
   - First pass: every "Known gaps" claim, every row of the API, configuration, data model, and background task tables, and a fixed random sample of 30 requirements for each spec (all requirements for `architecture.md` and `background-jobs.md`). For `data-model.md`, a script compared all 47 tables with the SQLAlchemy metadata, and all 34 revisions with `alembic/versions/`. For `configuration.md`, a script compared all 73 sections and 320 keys with the config classes.
   - Second pass: a strict check of the 1,450 requirements that were not in the sample. The reader found the code that enforces each statement, checked each number, and looked for a missing condition, a second code path, and an exception for one backend, one site, or one media type.
   - Third pass: the same strict check for the 760 requirements of the first pass.
3. **Result.** Each of the 2,210 requirements had a strict check against the code.
   - The first pass corrected 54 of 760 requirements (7 percent). This method was too weak.
   - The second pass corrected 330 of 1,450 requirements (23 percent).
   - The third pass corrected 214 of the 760 requirements (28 percent), also where the first pass found no error.
   - Most corrections made a statement narrower: a condition or an exception was missing. Three requirements could not be decided from the code and have the label "(Not verified.)".
   - The checks were readings of the code. They were not tests of a running app, unless an entry says so. Confirm an edge-case rule in the code before you build on it.
4. **Security review.** The repository is public. A separate pass removed unfixed security weaknesses from the public text (see "Known gaps" above). Independent readers then read the public text again for remaining weaknesses and for statements that became too broad.

The defect fixes of the baseline added 96 requirements, removed one, and changed others after these passes. The writer read the code and the tests for them. No second reader checked them.

The set has 2,305 requirements and 228 future items in 25 specs, and 14 themes in the roadmap. Run the check to print the current counts.

## How to keep the specs correct

- Change the owner spec in the same change as the code. Add, correct, or remove the requirement. Move a future item out of "Future direction" when the code implements it.
- Run `python3 specs/check_specs.py`. It exits with code 1 when a module, table, route, task, config section, or frontend route has no spec, or when a cited path or a link is broken.
- Use `python3 specs/check_specs.py --routes <prefix>` to list the OpenAPI paths of one route group, and `--inventory` to list all items that need a spec.
- When a defect in "Known gaps" is fixed, remove its row and add the requirement that the fix enforces.
