# MiraMedia — agent guide

## Commands

| Task | Command |
|---|---|
| Check (fast local gate, host: `uv` + Python 3.13 + `pnpm`; run `make frontend-bootstrap` once per fresh clone) | `make check` |
| Check (CI parity, needs Postgres + Chromium) | `make check-ci` |
| Test | `make test` |
| Lint | `make lint` |
| Format | `make format` |
| Format check | `make format-check` |
| Typecheck (backend) | `make ty` |
| Typecheck (frontend) | `make tsc` |
| Frontend tests | `make frontend-test` (= `cd web && pnpm test`; vitest, Node-only, no backend) |
| Frontend browser smoke | `make frontend-e2e` (= `cd web && pnpm run test:e2e`; install Chromium first) |
| Real frontend smoke | `make frontend-smoke-real` (= `cd web && pnpm run test:smoke`; needs Postgres + static export) |
| Frontend lint + format check | `make frontend-lint` |
| Frontend bootstrap | `make frontend-bootstrap` |
| README and documentation screenshots | `make screenshots` (requires Playwright Chromium), `make screenshots-check` (no browser) |
| Design lab (mockups of the current and future product; see `design/README.md`) | `make design-lab` (serves `http://127.0.0.1:8098/lab/`), `make design-check` (needs Playwright Chromium) |
| Frontend generate (non-build paths only) | `make frontend-generate` (= `cd web && pnpm run generate`) |
| OpenAPI regen | `make openapi` (backend must be importable; writes `web/public/openapi.json` and the Orval client in `web/src/lib/api/gen/`) |
| Set app version | `make bump VERSION=X.Y.Z` (only way to change the version; see Release commits below and the developer guide's "Versions and releases") |
| Dev stack up | `make up` (docker-compose.dev.yaml; `make dev` for watch mode) |

CI uses `UV_PYTHON=3.13` for all backend steps (see `.github/workflows/ci.yml`). The backend, postgres-integration and frontend jobs live in the reusable `.github/workflows/gates.yml`; CI and the tag-triggered Release workflow both call it, and release image builds need it.

## Architecture

FastAPI backend in `miramedia/` — per-domain modules: `shows`, `movies`, `torrents`, `indexers`,
`imports`, `streams`, `subtitles`, `playback`, `encode`, `watchlists`, `saved_views`, `events`, `metadata`, `auth`,
`notifications`, `requests`, `ops`, `logs`, `settings`, `updates`, `diagnostics`, `prune`, plus non-routed
`core`, `upcoming`, `observability`, `feeds`, `storage`, `viewing_sync`, `scheduler_tasks/`, and
`background_services.py`. Each routed module follows a router / service / repository split. API
prefix: `/api/v1/{domain}/` (exceptions: `upcoming` has the calendar links at
`/api/v1/users/me/calendar-feed-tokens` and `/api/v1/calendar/feed`; `core` routes at `/api/v1/health`, `/api/v1/features`,
etc.; `observability` at `/api/v1/analytics`). `diagnostics` consumes `storage` health summaries
and does not own storage rules. Diagnostics consumes encode queue snapshots and does not own
encode rules. Scheduled tasks in `scheduler_tasks/` compose `feeds` and
`viewing_sync`; they do not own those domain rules.

`prune` owns library expiry policy, candidate selection, and native file deletion. It reads
native `media_watch_state` only; it does not call viewing-sync or external media-server APIs.

Next.js 16 static-export SPA in `web/` — React 19, Tailwind v4, shadcn/ui.
See `web/CLAUDE.md` (→ `web/AGENTS.md`): read `node_modules/next/dist/docs/` before writing
any Next code — this version has breaking changes from training data.

Persistence: PostgreSQL 17 + SQLAlchemy ORM + Alembic migrations.
Background jobs: DBOS (durable Postgres queues and cron schedules, tables in the `dbos` schema) —
runtime in `miramedia/task_runtime.py`, task catalog and crons in `miramedia/scheduler.py`, task
implementations in `miramedia/scheduler_tasks/`, background service composition in
`miramedia/background_services.py`. A job interrupted by a crash runs again from the start, so
every task must be safe to repeat.
Config: TOML-based (`config.toml`), loaded via pydantic-settings (`miramedia/config.py`).

## Hard rules

- Always pass `--python 3.13` to `uv run` (libtorrent cp313 wheel-only).
- New SQLAlchemy models must be imported in `alembic/env.py` for autogenerate to see them.
- Run `make openapi` after any API change that affects request/response shapes.
- Document every new feature in the same change. Add an illustrated guide or update the relevant
  guide, including for features on existing screens. Use only the local public-domain demo library.
  Follow [the screenshot guide](web/content/docs/contributing-to-miramedia/documentation.mdx#screenshots).
- All designs live in `design/`: mockups in `design/looks/`, written feature designs in `design/features/`
  (ignored by Git except the published ones, because a design can describe an unfixed weakness).
  Do not put designs in `plans/` or anywhere else. When a visible part of the product changes, change
  the look `1-current` in the same way.
- Never edit `config.toml` (the live instance config); use `config.example.toml` for examples.
- Keep machine-specific dev CORS origins in the ignored `.env` as `MIRAMEDIA_CORS_URLS`; do not
  add personal LAN/Tailscale URLs directly to `docker-compose.dev.yaml`.
- Commit style: short imperative subject line, no Co-Authored-By or any AI co-author / "Generated with" trailer. Pass this rule to any spawned subagents.
- Release commits follow a fixed shape (see `81cb7c5`, `32b2bbb`, `83f779a`, `8ab845e`):
  - Subject: `Release X.Y.Z: <short summary of the headline changes>`.
  - Body: grouped bullet sections with title-case headers picked to fit the release
    (e.g. `Features`, `Reliability`, `Reliability / hardening`, `Refactor / architecture`,
    `Migrations / CI`, `Tooling / CI`, `Tests`). Only include sections that apply.
  - Final body line, always present:
    `Bump manifests to X.Y.Z (pyproject, uv.lock, web/package.json, openapi.json).`
  - Bump the version with `make bump VERSION=X.Y.Z` as part of the release commit. The source is
    `pyproject.toml` (`[project] version`); the command also writes the copies in `uv.lock`,
    `web/package.json`, and `web/public/openapi.json`. Never edit a copy by hand:
    `tests/test_version.py` fails when a copy differs from `pyproject.toml`. The backend reads
    `pyproject.toml` (`miramedia/version.py`) and the frontend reads `web/package.json`; there is
    no version env var. The command also runs `make screenshots`. Review the images and include
    `web/content/screenshots/` and `web/content/screenshots.sha256` in the release commit.
- Tests must remain DB-free (no live Postgres required to run the suite).

## Gotchas

- **libtorrent wheel**: cp313 only — CI pins `UV_PYTHON=3.13`; newer interpreters break the install.
- **Fresh-clone frontend**: `tsc` needs Next's generated route types (`PageProps`), which only
  `next build`, `next dev` or `next typegen` write. Run `make frontend-bootstrap` once per clone;
  `pnpm run typecheck` (`make tsc`) runs `next typegen` itself. Fumadocs MDX 16 compiles the docs
  collection inside the bundler (`defineDocs` from `fumadocs-mdx/macro` in `web/src/lib/source.ts`),
  so there is no generated `.source` folder and no pre-build step: `pnpm build` is plain
  `next build`.
- **ty config**: lives in `pyproject.toml` under `[tool.ty]`. Don't bulk-suppress diagnostics in
  new code — fix real bugs, configure stub noise specifically.
- **YAML folded scalars**: `#` inside a YAML folded/literal block is NOT a comment — it is literal
  text. (Bit us in compose files.)
- **Owned work and cancellation**: work that must finish even when its caller is cancelled (file
  deletes, DB rollback, password hashing, shutdown steps) runs in its own task and is awaited with
  `wait_owned` / `settle_owned` from `miramedia/owned_tasks.py`. Never call `Task.uncancel()`: the
  cancel count belongs to `asyncio.timeout`, `TaskGroup` or an AnyIO scope. Re-raise the caller's
  original `CancelledError`, and put a deadline inside owned work that can hang.
- **Idle-in-transaction**: never hold a DB session open across slow I/O (fan-out HTTP, SSE streams,
  file responses). Call `release_session_before_external_io(db)` before any blocking external call.

## Testing

- Async in unit tests: either bare `asyncio.run(coro)` (sync test fn) or
  `@pytest.mark.anyio` on an async test fn — both are established; pick per
  file consistency, do not mass-migrate. anyio is pinned in the dev group.
- FastAPI dependency overrides: use the `override_dependency` fixture from
  `tests/conftest.py` (see `tests/test_playback_router.py`), not a hand-rolled
  save/restore of `app.dependency_overrides`.
