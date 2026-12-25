# Quality and release

| | |
|---|---|
| Status | Shipped. |
| Code | `Makefile`, `tests/`, `.github/`, `miramedia/version.py`, `scripts/check_vendored_plugins.py`, the `[tool.*]` sections of `pyproject.toml` |
| ID prefix | QA |
| Baseline | Version 1.2.0 |

## Purpose

This spec states how a change to MiraMedia is checked, merged, documented, and released. It covers the commands, the test suites, the static checks, the GitHub workflows, the version process, and the rules for documentation, commits, and dependencies.

## Scope and ownership

This spec owns the `Makefile`, the backend test strategy, all files in `.github/`, the version source, the vendored plugin check, and the tool configuration in `pyproject.toml`.

Other specs own the subjects that the checks protect:

| Subject | Owner |
|---|---|
| `Dockerfile`, compose files, `scripts/startup.sh`, the smoke stack | [Architecture](architecture.md) |
| Alembic migrations and `scripts/migration_head_audit.py` | [Data model](data-model.md) |
| OpenAPI schema and the generated client | [API](api.md) |
| Vitest and Playwright test content, the docs site | [Frontend](frontend.md) |
| `config.example.toml` and `.env.example` | [Configuration](configuration.md) |
| Vendored subtitle plugins and their adapter | [Subtitles](domains/subtitles.md) |

Three kinds of rule appear below. A rule marked "Enforced" has a script, a test, or a workflow that fails. A rule marked "Applied" is true in the files now, but no check fails when a change breaks it. A rule marked "Policy" depends on the author and the reviewer.

## Commands

All commands run from the repository root. The quality commands run on the host, not in a container. They need `uv`, Python 3.13, and `pnpm`. Backend targets call `uv run --python 3.13`.

### Development stack

These targets use `docker compose -f docker-compose.dev.yaml`. Set `COMPOSE` to replace the `docker compose` command. Set `APP_SVC` or `FRONTEND_SVC` to change the service that a shell target opens.

| Target | What it runs | When to use it |
|---|---|---|
| `make help` | Prints the target list. | To find a command. |
| `make up` | `up -d --build` for `api`, `web`, and `db`. | To start development. |
| `make up-all` | The same with `--profile all`. It adds Prowlarr, qBittorrent, and Jackett. | To test external tools. |
| `make dev` | `up -d --build`, then `docker compose watch`. | To rebuild when a Dockerfile, manifest, or lock file changes. |
| `make down` | `down` with `--profile all`. | To stop all services. |
| `make logs` | `logs` with the value of `ARGS`, for example `ARGS="--follow api"`. | To read container logs. |
| `make ps` | `ps`. | To see the container state. |
| `make restart` | `restart`. | To load a new version after `make bump`. |
| `make app` | A shell in the `api` container. | To run a command in the backend container. |
| `make frontend` | A shell in the `web` container. | To run a command in the frontend container. |

### Checks and tests

| Target | What it runs | When to use it |
|---|---|---|
| `make check` | Nine fast checks. See [Local gates](#local-gates). | Before every push. |
| `make check-ci` | `make check` and the slow checks. | Before a pull request. |
| `make lint` | `ruff check .` | After a backend change. |
| `make format` | `ruff format .` It changes files. | To format backend code. |
| `make format-check` | `ruff format --check .` | To check the format without a change. |
| `make ty` | `ty check miramedia` | After a change to backend types. |
| `make test` | `pytest` with `MIRAMEDIA_LOG_FILE=/dev/null`. | To run the DB-free backend suite. |
| `make coverage` | `pytest --cov=miramedia --cov-report=term-missing` | To find lines without a test. It is not a gate. |
| `make integration-test` | `pytest -m integration tests/integration`, then `pytest -m postgresql tests/`. | After a change to SQL, a model, or a migration. |
| `make migration-head-audit` | `scripts/migration_head_audit.py` | After a new migration. |
| `make tsc` | `pnpm run typecheck` in `web/`. | After a frontend change. |
| `make frontend-test` | `pnpm test` (`vitest run`). | After a change to frontend logic. |
| `make frontend-lint` | `pnpm run lint`, then `pnpm run format:check`. | After a frontend change. |
| `make frontend-e2e` | `pnpm run test:e2e` | After a change to a covered browser flow. It needs Chromium. |
| `make frontend-smoke-real` | `pnpm run test:smoke`. It stops when `web/` has no `out` folder. | To test the static export with FastAPI and PostgreSQL. |
| `make screenshots-check` | `pnpm run screenshots:check` | After a change to a page, a guide, or a scene. |
| `make audit` | `pip-audit` on the locked production dependencies, then `pnpm audit --audit-level high`. | After a dependency change. |
| `make vendored-check` | `scripts/check_vendored_plugins.py` | To compare the vendored subtitle plugins with upstream. It needs the GitHub API. |

### Generation, setup, and release

| Target | What it runs | When to use it |
|---|---|---|
| `make frontend-bootstrap` | `pnpm install --frozen-lockfile`, then `make frontend-generate`. | Once for each fresh clone. |
| `make frontend-generate` | `pnpm run generate` (`next typegen`). | To write the route types without a build. |
| `make frontend-build` | `pnpm build` (`next build`). | To make the static export. |
| `make openapi-json` | Imports `miramedia.main` and writes `web/public/openapi.json`. No server is necessary. | As part of `make openapi`. |
| `make openapi` | `make openapi-json`, then Orval, which writes `web/src/lib/api/gen/`. | After a change to a request or response shape. |
| `make screenshots` | Builds the export and captures every scene in Chromium. | After a visible change. |
| `make design-lab` | Serves the design lab from `design/` on `127.0.0.1:8098`. It needs only Node. | To see the mockups of the current product and the future directions. |
| `make design-check` | Opens every design page and saved version in Chromium. It reports failed requests, script errors, requests to other hosts, sideways scroll, and low contrast. | After a change in `design/`. No CI job runs it. |
| `make bump VERSION=X.Y.Z` | Sets the version, then runs `make openapi` and `make screenshots`. | Only for a release commit. |
| `make plans-link` | Links the local, untracked plans folder into a worktree. | Once for each worktree, for maintainers. |

## Local gates

`make check` is the fast gate. It runs these targets in this order: `lint`, `format-check`, `ty`, `test`, `tsc`, `frontend-test`, `frontend-lint`, `screenshots-check`, `migration-head-audit`. It needs no database and no browser.

`make check-ci` runs these steps in order:

1. `make check`.
2. `make frontend-build`.
3. `make openapi`, then a check with `git status --porcelain` on `web/public/openapi.json` and `web/src/lib/api/gen/`.
4. `make integration-test`.
5. `make frontend-e2e`.
6. `make frontend-smoke-real`.
7. `pnpm run screenshots --verify` in `web/`.

It needs `MIRAMEDIA_TEST_DATABASE_URL` for a disposable PostgreSQL database and an installed Playwright Chromium.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-001 | `make check` must pass before every push. | Policy |
| REQ-QA-002 | `make check` must run without PostgreSQL and without a browser. | Enforced by its targets |
| REQ-QA-003 | `make check-ci` must fail when a regenerated OpenAPI file or client file differs from the committed copy. An uncommitted change to these files also fails. | Enforced |
| REQ-QA-004 | `make frontend-smoke-real` must stop with an error when the static export does not exist. | Enforced |
| REQ-QA-005 | Every backend `uv run` command on the host and in CI must use `--python 3.13`. The `libtorrent` wheel exists only for cp313. The container commands in `scripts/startup.sh` do not use the option, because the image has only Python 3.13. | Policy. The `Makefile` and the workflow files apply it. |

`make check-ci` does not cover the image build, the dependency audit, the Alembic upgrade command with `--verify-db`, or the frozen lock installation. Only CI runs those steps.

## Backend tests

### Layout

The `tests/` folder has 389 entries: 380 test files, 5 helper modules, and 4 folders (`tests/fakes/`, `tests/fixtures/`, `tests/integration/`, and the Python cache). The top-level test files hold 4,026 test functions before parameters expand. The files are in one flat folder. The name of a file states its subject. The table groups the 380 files by subject, and the counts come from the file names.

| Domain | Files | Subjects |
|---|---|---|
| Torrents and downloads | 49 | Clients, completion gate, screening, blocks, automatic download, quality upgrades, release parsing |
| Imports | 44 | Archives, matching, queue, scan claim, ignored paths, integrity, library watcher |
| Indexers and search | 38 | Sites, mirrors, scoring, Cloudflare, Diagnose |
| Library | 30 | Shows, movies, naming, media state, preferences, specials |
| Auth | 28 | Passwords, sessions, API tokens, OIDC, first admin |
| Scheduler, tasks, startup, and database sessions | 19 | Task runtime, leadership, worker health, startup, teardown |
| Settings and configuration | 20 | Overrides, revisions, secret masks, connection tests, example files |
| Notifications and events | 16 | Fan-out, throttle, delivery health, webhooks, event bus |
| Encode | 15 | Policy, commands, preview, commit, recovery |
| Playback and streams | 15 | Progress, watched state, HLS, transcode |
| Metadata | 13 | Provider mapping, caches, posters |
| Status, storage, and updates | 13 | Diagnostics, storage health, version comparison |
| Requests | 11 | Native requests, Seerr sync |
| Subtitles | 11 | Providers, plugins, matching, the vendored plugin check |
| Test harness and repository guards | 11 | Fakes, smoke stack, import order, version |
| HTTP and security | 11 | Rate limits, headers, log redaction, pagination, XML safety |
| Bazarr shim | 9 | Sonarr and Radarr schemas, authorization, client |
| Prune | 9 | Eligibility, disk deletion, router |
| Feeds | 7 | Cursor, bind, repository, scheduler |
| Viewing sync | 6 | Matcher, proposals, repository |
| Watchlists | 5 | Router, service, automatic removal |

### DB-free rule

`make test` must need no live PostgreSQL. The default options in `pyproject.toml` are `-q --ignore=tests/integration -m 'not postgresql'`. The tests replace the database with these parts:

| Part | Purpose |
|---|---|
| `tests/fakes/db.py` | `FakeDb` is a session with no-op commit, rollback, flush, execute, and close. `RecordingSession` records statements and returns configured rows. |
| `tests/fakes/repositories.py` | In-memory repositories for shows, movies, torrents, requests, settings, playback, and watchlists. It also has builders such as `make_show`. |
| `tests/fakes/services.py` | Builds real services on the fake repositories. `run_async` runs a coroutine. |
| `tests/fakes/auth.py` | `MemoryUserDatabase` drives the real user manager. |
| `tests/fakes/config.py`, `tests/fakes/scheduler.py` | Fake configuration and task dependencies. |
| `tests/oauth_test_helpers.py`, `tests/archive_test_helpers.py` | OIDC client mocks and archive builders. |
| `tests/fixtures/` | 47 recorded inputs: 28 indexer pages, 9 metadata responses, 7 subtitle responses, and 3 contract files. |

`tests/conftest.py` defines the shared fixtures:

| Fixture | Scope | Effect |
|---|---|---|
| `_mock_oidc_openid_client_factory` | Every test | Replaces the OIDC client factory in `miramedia/auth/runtime.py`. |
| `_reset_settings_mutation_isolation` | Every test | Resets the auth runtime, the settings mutation state, and the live overrides. |
| `_isolate_notification_delivery_health` | Every test | Replaces the delivery health state. The test fails when it leaves a live drain. |
| `task_queue_calls` | Every test | Records enqueued tasks in a list. It does not replace the task runtime for tests with the `postgresql` or `integration` marker. |
| `override_dependency` | On request | Overrides a FastAPI dependency and restores the earlier mapping, also after a failure. |

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-010 | The default suite must not collect `tests/integration/`. It must deselect each test with the `postgresql` marker. Pytest still imports the files that hold these tests. | Enforced |
| REQ-QA-011 | A test without a PostgreSQL marker must not write to the task queue. `task_queue_calls` records the call. | Enforced |
| REQ-QA-012 | A test must use `override_dependency` to replace a FastAPI dependency on the application. It must not save and restore `app.dependency_overrides` by hand. Older tests still set it by hand. See [Limits and defects](#limits-and-defects). | Policy |
| REQ-QA-013 | An async test must use `asyncio.run` in a sync test function, or `@pytest.mark.anyio` on an async test function. The author must follow the style of the file. Exception: the PostgreSQL suites and `tests/test_scheduler_container_recipe.py` run coroutines on their own event loop with `run_until_complete`. | Policy |
| REQ-QA-014 | A change must not convert test files from one async style to the other in bulk. | Policy |
| REQ-QA-015 | A `DeprecationWarning` that Python attributes to a `miramedia` module must fail the test. The rule does not cover `PendingDeprecationWarning` or `FutureWarning`. | Enforced by `filterwarnings` |

At the baseline, 132 top-level test files call `asyncio.run` and 32 use the `anyio` marker. Five files use both.

### Test policy

The owner sets this policy.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-020 | A change must have a test when the behavior can break without a visible sign. Business logic, parsing, state transitions, and persistence are in this group. (Not verified.) | Policy |
| REQ-QA-021 | Each fixed defect must have a regression test. (Not verified.) | Policy |
| REQ-QA-022 | A test must not check markup, CSS classes, snapshots, static text, constants, or the number of mock calls. (Not verified.) | Policy |

### Repository guards

Some tests protect the repository itself:

| Test file | What it protects |
|---|---|
| `tests/test_version.py` | The version copies equal `pyproject.toml`. |
| `tests/test_config_example_drift.py` | `config.example.toml` mentions every `BasicConfig` field in `[misc]`. |
| `tests/test_environment_documentation.py` | `.env.example` agrees with the runtime defaults that the test lists. |
| `tests/test_service_layer_purity.py` | The listed service modules do not use `HTTPException`. |
| `tests/test_import_order_independence.py`, `tests/test_settings_import_contract.py` | Modules load without a circular import. |
| `tests/test_smoke.py` | The application and its OpenAPI schema build without a database. |
| `tests/test_auth_contract.py` | Password hashes, tokens, and auth routes stay compatible with recorded values. |
| `tests/test_guessit_corpus.py` | Release name parsing gives the reviewed results. |
| `tests/test_check_vendored_plugins.py` | The plugin check works offline with a fake GitHub API, and the recorded commit is valid. |

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-023 | An author must not regenerate the auth golden values or `tests/fixtures/auth_openapi_contract.json` to make a test pass. Only a deliberate API change permits a new fixture. | Policy, stated in `tests/test_auth_contract.py` |

### PostgreSQL tests

Two suites use real SQL. `make integration-test` runs both.

| | `integration` marker | `postgresql` marker |
|---|---|---|
| Location | `tests/integration/`, 31 test files, 161 test functions | 5 files directly in `tests/` |
| Selection | `pytest -m integration tests/integration` | `pytest -m postgresql tests/` |
| Database URL | `MIRAMEDIA_TEST_DATABASE_URL`, then `DATABASE_URL` | `MIRAMEDIA_TEST_DATABASE_URL` only, through `tests/pg_disposable.py` |
| No URL | The test fails with setup instructions. | The test is skipped. |
| Name guard | The name must contain `test` or `integration`. `MIRAMEDIA_INTEGRATION_ALLOW_ANY_DATABASE=1` turns the guard off. | The name must contain `test` or `integration`. No override exists. |

`tests/test_preference_cleanup_postgresql.py` has the `postgresql` marker but uses the URL rules of the `integration` column.

The five `postgresql` files are `tests/test_import_queue_rebuild_postgresql.py`, `tests/test_media_state_postgresql.py`, `tests/test_oauth_provider_migration.py`, `tests/test_preference_cleanup_postgresql.py`, and `tests/test_specials_migration_audit.py`.

The harness in `tests/integration/conftest.py` does this work:

1. It waits up to 30 seconds for the database.
2. It runs `alembic upgrade head` once for each session.
3. It truncates every table in the `public` schema except `alembic_version`, before and after each test.
4. It replaces the import queue rebuild with a no-op.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-030 | The `integration` harness must refuse a database whose name contains neither `test` nor `integration`, unless `MIRAMEDIA_INTEGRATION_ALLOW_ANY_DATABASE` is `1`. | Enforced |
| REQ-QA-031 | `tests/pg_disposable.py` must refuse the `miramedia` database and must ignore `DATABASE_URL`. | Enforced by `tests/test_pg_disposable_safety.py` |
| REQ-QA-032 | The integration suite must check that the ORM models and the migrated schema agree on tables, columns, nullability, unique constraints, and foreign keys. It does not compare indexes, column types, or server defaults, and it ignores database tables that have no model. | Enforced by `tests/integration/test_model_migration_parity.py` |

### Coverage

`make coverage` prints missing lines for `miramedia`. The repository has no `[tool.coverage]` section and no minimum value. CI does not run coverage.

### Frontend tests

[Frontend](frontend.md) owns these suites.

| Suite | Contents | Conditions |
|---|---|---|
| Vitest | 100 test files in `web/src/` | Node. No backend and no browser. |
| Playwright, `web/playwright.config.ts` | Browser specs in `web/e2e/` on desktop, phone, and landscape phone projects | Chromium only. The specs intercept every API request. Default port 43117. CI permits 2 retries. |
| Playwright, `web/playwright.smoke.config.ts` | One spec, `web/e2e-smoke/real-dashboard.spec.ts` | Real FastAPI and PostgreSQL through `scripts/smoke_stack.py`. Default port 43219. CI permits 1 retry. |

## Static checks

### Ruff

`pyproject.toml` lists the enabled rule groups in `select`. It does not use the Ruff default set. The ignored rules are `COM812`, `E501`, `FAST003`, `FIX002`, `TD002`, and `TD003`. A comment names the groups that are still off: `BLE`, `C90`, `CPY`, `D`, `DOC`, `FBT`, `PL`, `RSE`, `SLF`, `SIM`, and `TC`.

Ruff does not check `alembic/versions/`, `miramedia/subtitles/plugins/vendored/`, or Markdown and MDX files. The formatter uses double quotes and LF line ends. Tests can use `assert`, fixture passwords, and functions without annotations.

### ty

`ty` checks the `miramedia` package only. It does not check `tests/`, `scripts/`, or `alembic/`.

`[tool.ty.rules]` turns off one rule for the project: `invalid-parameter-default`. Repository update methods use `...` as the value for "not provided", and `ty` does not accept that pattern. The file also has 31 `[[tool.ty.overrides]]` blocks. Each block names its files and rules, and a comment states the reason, for example missing `libtorrent` type stubs.

### Frontend checks

- `pnpm run typecheck` runs `next typegen`, then `tsc --noEmit`. `tsc` needs the generated route types, for example `PageProps`. Use `pnpm run typecheck:generated` when the types exist.
- `oxlint` uses `web/.oxlintrc.json`. The generated client is not checked. `typescript/no-explicit-any` and `react/rules-of-hooks` are errors.
- `oxfmt --check .` uses `web/.oxfmtrc.json`. It ignores Markdown, MDX, `web/public/openapi.json`, and the generated client.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-040 | Backend code must pass `ruff check .`, `ruff format --check .`, and `ty check miramedia`. | Enforced |
| REQ-QA-041 | New code must not suppress `ty` diagnostics in bulk. The author must fix a real defect. A suppression for a stub gap must name the file, the rule, and the reason. | Policy |
| REQ-QA-042 | Frontend code must pass `tsc`, `oxlint`, and `oxfmt --check`. Only an `oxlint` rule at the error level fails the check. A warning does not. `oxlint` and `oxfmt` skip the generated API client. | Enforced |
| REQ-QA-043 | Vendored plugins must not be linted or formatted, because they are exact copies. | Enforced by the Ruff exclusion |

## Continuous integration

Five workflow files are in `.github/workflows/`.

| Workflow | Trigger | Purpose |
|---|---|---|
| `.github/workflows/ci.yml` | Push to `main`, every pull request, manual | All checks for a change |
| `.github/workflows/gates.yml` | Called by another workflow | The shared gates |
| `.github/workflows/release.yml` | Push of a tag that matches `v*.*.*` | Images and the GitHub release |
| `.github/workflows/docs.yml` | Push to `main` that changes `web/**` or the workflow file, manual | GitHub Pages |
| `.github/workflows/vendored-plugins.yml` | Monday at 06:17 UTC, manual | Vendored plugin check |

### Shared gates

`.github/workflows/gates.yml` holds the fast and deterministic jobs. CI calls it for every change. Release calls it for every tag. The browser suites, the image build, and the dependency audit are not in this file, because they are slow or can fail for a reason outside the commit.

| Job | Steps |
|---|---|
| `backend` | `uv sync --frozen`, Ruff lint, Ruff format check, `ty`, `pytest` |
| `postgres-integration` | `postgres:17-alpine` service, `uv sync --frozen`, migration head audit, `alembic upgrade head` on a clean database, head audit with `--verify-db`, both PostgreSQL suites |
| `frontend` | Frozen `pnpm` installation, screenshot check, Next build cache, `next typegen`, Vitest, lint, format check, `tsc`, `pnpm build` |

The input `release_screenshots` is `false` by default. When it is `true`, the `frontend` job also installs Chromium, captures all screenshots from the build, and uploads them as the `docs-screenshots` artifact for 1 day.

`scripts/migration_head_audit.py` fails when the repository has no Alembic head or more than one. With `--verify-db` it also fails when the database revision differs from the repository head.

### CI jobs

| Job | Condition | Steps |
|---|---|---|
| `gates` | Always | Calls the shared gates. |
| `types-drift` | Pull requests. The steps run only when a backend, manifest, client, or OpenAPI path changes. | Runs `make openapi`. Fails when an OpenAPI file differs from the commit. |
| `frontend-e2e` | Always | Installs Chromium and runs the intercepted browser suite. |
| `frontend-smoke-real` | Always | Builds the static export, runs the real smoke test with PostgreSQL 17, then runs `pnpm run screenshots --verify`. Uploads the Playwright artifacts after a failure. |
| `openapi-sync` | Push to `main` | Runs `make openapi`. When files change, it force-pushes the branch `chore/openapi-sync` and opens or updates one pull request. It never pushes to `main`. |
| `docker-build` | Always | Builds the `app` target for `linux/amd64` without a push. |
| `security-audit` | Always | `pip-audit --strict` on the locked production dependencies. `pnpm audit --audit-level high` is only for information. |

A new run for the same ref cancels the older CI run.

### Docs deploy

`.github/workflows/docs.yml` runs the screenshot check and builds the static export with `BASE_PATH=/miramedia`. It points the API reference at the committed `openapi.json`. It replaces the site root with a redirect to `/docs/`, because GitHub Pages has no backend. The `deploy` job then publishes the export to GitHub Pages. A new run cancels the older run.

### Vendored plugin check

`scripts/check_vendored_plugins.py` uses only the standard library. It reads `UPSTREAM_REPOSITORY` and `UPSTREAM_COMMIT` from `miramedia/subtitles/plugins/vendored/__init__.py`. It compares the git blob hash of each local plugin with the file at the recorded commit and at the head of the upstream default branch. Six plugins are vendored at the baseline.

| Exit code | Meaning | Workflow action |
|---|---|---|
| 0 | The copies match upstream. | Closes the open issue. |
| 1 | Upstream has a different version, or removed a plugin. | Opens or updates one issue. |
| 2 | A local file differs from the recorded commit. This code has priority over code 1. | Opens or updates one issue. |
| 3 | The check could not run. | The job fails. |

The issue title is "Vendored subtitle plugins differ from upstream". The job stops after 10 minutes. To update the plugins, copy the upstream files without changes and update `UPSTREAM_COMMIT`. Put MiraMedia behavior in `miramedia/subtitles/plugins/adapter.py`.

### CI rules

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-050 | CI and Release must call the same `gates.yml` file. | Applied in the workflow files |
| REQ-QA-051 | Every CI job that installs the Python dependencies on the runner must set `UV_PYTHON` to `3.13`. `libtorrent` has cp313 wheels only. An image build does not set the variable, because its base image has only Python 3.13. | Applied in the workflow files |
| REQ-QA-052 | Every external action must use a full commit SHA. A comment must state the version. | Applied in all five files. No check enforces it. |
| REQ-QA-053 | CI must install the project dependencies from the lock files with `uv sync --frozen` and `pnpm install --frozen-lockfile`. In CI and in the shared gates, `UV_FROZEN` must stop each `uv` command from changing the lock file. The image build uses `uv sync --locked`. The `security-audit` job exports the Python lock file and must use a fixed version of `pip-audit`. | Applied in the workflow files |
| REQ-QA-054 | A pull request that changes the API without the regenerated files must fail in `types-drift`. | Enforced |
| REQ-QA-055 | A second Alembic head must fail the gates. | Enforced |
| REQ-QA-056 | A clean database must reach the repository head with `alembic upgrade head`. | Enforced |
| REQ-QA-057 | A job that writes packages, contents, pages, issues, or pull requests must declare that permission. In `.github/workflows/vendored-plugins.yml` the workflow declares it. | Applied in the workflow files |
| REQ-QA-058 | CI can cache `uv` packages, `pnpm` packages, the Next build cache, and image layers. The Next cache step must not hold the static export. The image layer cache can hold it, because `mode=max` also stores the layers of the frontend build stage. | Applied in the workflow files |
| REQ-QA-059 | A vendored plugin must equal the upstream file at the recorded commit. | Checked each week |
| REQ-QA-114 | Each workflow file must declare `permissions` at the top level with `contents: read`. | Applied in the workflow files |

## Versions

`[project] version` in `pyproject.toml` is the only source. `miramedia/version.py` reads it at import and gives `APP_VERSION` to the API and the update check. It has no fallback value. A missing file is a packaging fault, and the image build imports the module to find that fault. No environment variable sets the version.

| Copy | Writer | Reader |
|---|---|---|
| `uv.lock` | `uv version` | `uv` |
| `web/package.json` | `pnpm pkg set version` | `web/next.config.ts`, which sets `NEXT_PUBLIC_VERSION` |
| `web/public/openapi.json` | `make openapi` | The API reference on the docs site |

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-060 | The version must change only through `make bump VERSION=X.Y.Z`. No one must edit a copy by hand. | Policy |
| REQ-QA-061 | `make bump` must accept only three numbers with dots. It must refuse `v1.2.0` and `1.2.0-rc1`. | Enforced |
| REQ-QA-062 | The test suite must fail when a copy differs from `pyproject.toml`. | Enforced by `tests/test_version.py` |
| REQ-QA-063 | The image build must fail when the application cannot read its version. | Enforced by `Dockerfile` |
| REQ-QA-064 | A contributor must not change the version in a pull request. The maintainer sets it at release time. | Policy |

The Docker build argument `VERSION` sets only the image label.

## Release process

1. On `main`, run `make bump VERSION=X.Y.Z`. The command needs Playwright Chromium. It sets the version, regenerates the OpenAPI files, and refreshes the screenshots.
2. Compare each new feature with its guide. Review the images. Run `make check`.
3. Commit all changed files, including `web/content/screenshots/` and `web/content/screenshots.sha256`.
4. Create the tag `vX.Y.Z` and push `main` and the tag.

### Release commit

- Subject: `Release X.Y.Z: <short summary>`.
- Body: groups of bullets under title-case headings, for example `Features`, `Reliability`, `Migrations / CI`, and `Tests`. Use only the groups that apply.
- Last line, always: `Bump manifests to X.Y.Z (pyproject, uv.lock, web/package.json, openapi.json).`

### Release workflow

`.github/workflows/release.yml` runs four stages. Each stage needs the stage before it.

1. `gates` runs the shared gates with `release_screenshots: true`.
2. `build` makes four images: the targets `app` and `app-cf`, each for `linux/amd64` and `linux/arm64`. Each platform uses its native runner. The job puts the fresh screenshots into the bundled docs. It fails when the tag differs from `pyproject.toml` or `web/package.json`. It pushes each image by digest.
3. `merge` joins the platform digests into one manifest for each target and applies the tags.
4. `github-release` creates the GitHub release with generated notes. The title is the tag name. It then attaches `docker-compose.yaml` and `config.example.toml`. The installation guides download these files from the latest release.

| Image | Contents | Tags that the workflow lists |
|---|---|---|
| `ghcr.io/miramedia-app/miramedia` | The `app` target, without Chromium | `X.Y.Z`, `X.Y`, `X`, `latest` |
| `ghcr.io/miramedia-app/miramedia-cf` | The `app-cf` target, with Chromium for the native Cloudflare solver | `X.Y.Z`, `X.Y`, `X` |

The image tags have no `v` prefix.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-070 | A tag must not publish an image when a shared gate fails. | Enforced |
| REQ-QA-071 | A tag must not publish an image when it differs from `pyproject.toml` or `web/package.json`. | Enforced |
| REQ-QA-072 | All image builds of one release must bundle the same set of screenshots. | Enforced by the shared artifact |
| REQ-QA-073 | Each published image tag must support `linux/amd64` and `linux/arm64`. | Applied in the workflow file |
| REQ-QA-074 | The release workflow must attach `docker-compose.yaml` and `config.example.toml` to each release that it creates. The workflow in the tag `v1.2.0` and in older tags does not have this step. | Applied in the workflow file |
| REQ-QA-075 | A release commit must have the subject, the groups, and the last line that this section states. | Policy |

## Documentation and screenshots

The guide is `web/content/docs/contributing-to-miramedia/documentation.mdx`. The gallery is `web/content/screenshots/`. The README and the docs site use the same 72 images.

To document a feature:

1. Add or extend a guide. State what the user can do, how to start, and the expected result. Give a separate workflow its own page, and add the page to `meta.json`.
2. Add sample data to `web/scripts/screenshots/library.mjs` or `web/scripts/screenshots/settings.mjs`.
3. Add a scene to `web/scripts/screenshots/scenes.mjs`.
4. Put the image next to the steps that it shows, with descriptive alt text.
5. Run `make screenshots` and `make screenshots-check`. Review the images.

`make screenshots` opens the real frontend in offline Chromium. It serves files from the static export and intercepts the API requests. It needs no server, database, or login. It writes the images only after all captures succeed.

`make screenshots-check` needs no browser. It runs the unit tests for the coverage script. Then it checks the routes, scenes, guides, image links, alt text, and media records. Last, it compares a SHA-256 checksum of the version, the capture scripts, the demo media, and the images. `pnpm run screenshots --verify` makes the same comparison and then captures every scene without a file change. No check compares pixels.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-080 | Each new feature must have an illustrated guide in the same change. This rule includes a feature on an existing screen. | Policy, partly enforced |
| REQ-QA-081 | Every application route except the listed redirects and the docs routes must have a scene. | Enforced |
| REQ-QA-082 | Every page in the `features`, `user-guide`, `configuration`, and `advanced-features` sections must have a local screenshot with alt text and an entry in `meta.json`. | Enforced |
| REQ-QA-083 | Every scene must appear in a guide of those sections. | Enforced |
| REQ-QA-084 | Screenshots must use only the local public-domain demo library. Each media file must have a record in `web/content/docs/screenshot-sources.mdx`. | The record is enforced. The copyright status is policy. |
| REQ-QA-085 | Sample data must not contain real accounts, files, API keys, or server addresses. | Policy |
| REQ-QA-086 | The committed images must match the version and the capture inputs. | Enforced by the checksum |

## Commits and pull requests

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-090 | A commit subject must be short and imperative. | Policy |
| REQ-QA-091 | A commit message must not have a co-author trailer or a "Generated with" trailer. | Policy |
| REQ-QA-092 | A commit must not contain `config.toml`, the live configuration. Use `config.example.toml` for examples. | Policy |
| REQ-QA-093 | A pull request with an API change must include the output of `make openapi`. A direct push to `main` does not fail. The `openapi-sync` job then opens or updates a pull request with the output. | Enforced by `types-drift` on pull requests |
| REQ-QA-094 | `alembic/env.py` must import each new SQLAlchemy model. | Policy |

`CONTRIBUTING.md` asks for an issue before a large change. `.github/ISSUE_TEMPLATE/` has a bug report, a feature request, and links to the docs and the troubleshooting page. Blank issues are permitted. The repository has no pull request template and no `CODEOWNERS` file.

## Dependencies

`pyproject.toml` sets version floors, and `uv.lock` pins the exact versions. The project supports only Python 3.13 (`>=3.13,<3.14`). `web/package.json` pins `pnpm` 12.29.0, and `web/pnpm-lock.yaml` pins the frontend packages. `web/pnpm-workspace.yaml` sets the packages that can run build scripts and two version overrides. The base images in `Dockerfile` have digests.

`.github/dependabot.yml` checks for updates each week:

| Ecosystem | Folder | Groups and limits |
|---|---|---|
| `github-actions` | `/` | No group |
| `uv` | `/` | One group for minor and patch updates. At most 10 open pull requests. |
| `docker` | `/` | No group. It ignores major Node updates, because the `Dockerfile`, CI, and the dev compose file must change together. |
| `npm` | `/web` | One group for minor and patch updates. At most 10 open pull requests. |

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-100 | A dependency must have a release in the last 12 months, human commits in the last 6 months, and no maintenance-mode notice. | Policy of the owner |
| REQ-QA-101 | When a dependency does not meet REQ-QA-100, the project must replace it or own the code. | Policy of the owner |
| REQ-QA-102 | A known vulnerability in a locked production Python dependency must fail CI. | Enforced by `pip-audit --strict` |

## Local development

The dev stack in `docker-compose.dev.yaml` has three core services:

| Service | Host port | Behavior |
|---|---|---|
| `web` | 5555 | Next dev server. It sends `/api/*` requests to `api`. |
| `api` | 8001 | FastAPI with development reload. The source folders `miramedia/` and `alembic/` and the file `pyproject.toml` are mounted. |
| `db` | 5433 | PostgreSQL 17 |

The `external` and `all` profiles add Prowlarr, qBittorrent, and Jackett. For the first run, copy `config.dev.toml` to the `res/config` folder as `config.toml`, and copy `web/.env.example` to a file named `.env` in `web/`. Then run `make up`.

| ID | Requirement | Type |
|---|---|---|
| REQ-QA-110 | A fresh clone must run `make frontend-bootstrap` once before the frontend checks. | Policy |
| REQ-QA-111 | Personal CORS origins must go in the ignored `.env` file as `MIRAMEDIA_CORS_URLS`, not in `docker-compose.dev.yaml`. | Policy |
| REQ-QA-112 | A worktree that shares the `.venv` folder of another checkout must use `uv run --no-sync`. | Policy of the owner |
| REQ-QA-113 | A worktree must not use a symbolic link for `web/node_modules`. Install the packages in that worktree. | Policy of the owner |

The `Makefile` targets do not pass `--no-sync`. In a worktree with a shared `.venv`, set `UV_NO_SYNC=1` for the `make` command.

## Known gaps

### Conflicts between the docs and the code

- The `make check` row in `README.md` does not list `screenshots-check`. The `make check-ci` row does not list the screenshot capture.
- The developer guide says that `make frontend-bootstrap` generates Fumadocs collections. The target runs only `pnpm install` and `next typegen`. A comment in `Dockerfile` has the same old statement.
- The developer guide lists TanStack Table, react-hook-form, and zod in the frontend stack. `web/package.json` contains none of them.
- A comment in `docker-compose.yaml` gives `:v0.2.0` as an example of an image tag. The release workflow makes tags without `v`.
- `make help` says that `make audit` mirrors the CI job. The local target fails on a `pnpm audit` finding, but the CI step continues.

### Limits and defects

- Only one job, in `.github/workflows/vendored-plugins.yml`, has a time limit in its workflow file.
- The release gates do not include the browser suites, the real smoke test, or the dependency audit.
- The release job runs `gh release create` with no check for an existing release. A new attempt after a failed asset upload can stop at the create step.
- The release job creates the release before it uploads the assets. A failed upload leaves a public release without `docker-compose.yaml` and `config.example.toml`.
- `README.md` and the installation guides download both files from the latest release. The upload step is newer than the tag `v1.2.0`. The links work before the next release only if a person attached the files by hand. (Not verified.)
- 38 test files in `tests/` set `app.dependency_overrides` by hand, for example `tests/test_settings_routes.py` and `tests/test_rate_limit.py`. This breaks REQ-QA-012.
- The schema parity test does not see a missing index, a wrong column type, or a wrong server default (`tests/integration/test_model_migration_parity.py`).
- The docs site deploys from `main`, not from a tag. It can describe a feature that no release contains.
- `scripts/startup.sh` calls `uv run` without `--python 3.13`. `CLAUDE.md` tells the author to always use the option.
- No check enforces the action SHA rule, the commit message rules, or the test policy.
- A new control on an existing page can pass the screenshot check without a new guide or image.
- `ty` does not check `tests/`, `scripts/`, or `alembic/`. Two override blocks in `pyproject.toml` name `miramedia/exceptions.py` with the same rule. The comment for `miramedia/indexers/backends/torznab_mixin.py` says that the suppression hides latent defects.
- `pyproject.toml` still names the folders `metadata_relay` and `Writerside`, which do not exist.
- Without `ffmpeg` and `ffprobe` on the host, one test in `tests/test_mediainfo.py` is skipped.
- Without a database URL, most `postgresql` tests are skipped but the `integration` tests fail. The two suites also have different rules for `DATABASE_URL`.

### Not verified

- The docs say that the `-cf` image has no `latest` tag. The workflow does not list that tag, but it also does not set the `flavor` option of `docker/metadata-action`. The registry was not checked.
- The state of the dependency pull requests comes from a list of 2026-12-24. GitHub was not checked again.
- No test, build, or workflow was run for this spec.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-QA-01 | Review the eight open dependency update pull requests. See [Open dependency updates](#open-dependency-updates). | Candidate | Open pull requests, listed on 2026-12-24 |
| FUT-QA-02 | Support Python 3.14 when `libtorrent` publishes wheels for it. Change `requires-python`, `UV_PYTHON`, the `uv` base image, and the `--python` arguments together. | Candidate | Comment in `pyproject.toml` |
| FUT-QA-03 | Remove the timing risk from `tests/test_scheduler_container_recipe.py` and the HLS cancel tests in `tests/test_transcode.py`. The HLS tests wait in loops of 200 event loop turns. A wait for the event itself removes the limit. | Candidate | Review round 57 (local plan index) |
| FUT-QA-04 | Replace `latest` tags in the compose files, so that an old installation can be built again with the same images. `docker-compose.yaml` and `docker-compose.synology.yaml` use `latest` for the application. The dev file uses it for the external tools. | Candidate | Plan 384 (local plan) |
| FUT-QA-05 | Turn on more Ruff groups, including broad exceptions (`BLE`) and complexity (`C90`). Remove `ty` overrides when the code or the stubs permit it. | Candidate | Comments in `pyproject.toml` |
| FUT-QA-06 | Remove two ignored test warnings. Use signing keys of at least 32 bytes in the auth tests, and set cookies on the test client and not on each request. | Candidate | Comments in `pyproject.toml` |
| FUT-QA-07 | Check in a running application the UI fixes that were tested only with mocked data. The records do not show whether a later manual check covered them. | Candidate | Review rounds 46 to 52 (local plan index) |
| FUT-QA-08 | Set a time limit for each job in every workflow. | Proposal | Gap in the workflow files |

### Open dependency updates

The list has eight pull requests. The oldest is from 2026-08-31. The working tree already has the target version, or a newer one, for five of them.

| Pull request | Update | Working tree |
|---|---|---|
| 64 | npm group of 11 packages, with TypeScript 7.1 and Next 16.5.3 | Next 16.5.2, TypeScript `^7.0.2` |
| 63 | Python group of 4 packages | Not verified. The list does not name the packages. |
| 48 | `docker/build-push-action` 7.4.0 | 7.4.0 |
| 47 | `docker/setup-buildx-action` 4.4.1 | 4.4.1 |
| 44 | `astral-sh/setup-uv` 10.1.0 | 10.4.2 |
| 43 | `pnpm/action-setup` 6.1.0 | 6.1.1 |
| 39 | `actions/deploy-pages` 5.0.1 | 5.0.1 |
| 37 | Digest of the `astral-sh/uv` base image | Not verified. The list does not give the digest. |

### Open questions

- Can the maintainer close pull requests 48, 47, 44, 43, and 39 as superseded?
- Must the release gates include the browser suites, or is the CI result on `main` sufficient?
- Must the compose files name a release version, a digest, or a variable that the operator sets?
- Which Ruff group must come first?
