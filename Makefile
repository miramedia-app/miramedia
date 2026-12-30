SHELL := /bin/bash

# Docker Compose command (override if needed)
COMPOSE ?= docker compose
DC := $(COMPOSE) -f docker-compose.dev.yaml

# Log args passthrough, e.g.:
# make logs ARGS="--follow --tail=100"
ARGS ?=

# Service names (override if your compose uses different names)
APP_SVC ?= api
FRONTEND_SVC ?= web

.PHONY: help up up-all dev down logs ps restart app frontend openapi openapi-json bump \
	lint format format-check ty test coverage integration-test migration-head-audit check check-ci audit audit-python vendored-check \
	frontend-bootstrap frontend-generate screenshots screenshots-check \
	tsc frontend-build frontend-test frontend-e2e frontend-smoke-real frontend-lint design-lab design-check plans-link

help:
	@echo "Usage:"
	@echo "  Docker lifecycle (docker-compose.dev.yaml):"
	@echo ""
	@echo "  make up                     # Up core stack (api/web/db), build if needed"
	@echo "  make up-all                 # Up core + external tools (prowlarr/qbittorrent/jackett)"
	@echo "  make dev                    # Up + watch host files; rebuild on Dockerfile/lockfile change"
	@echo "  make down                   # Tear down stack"
	@echo "  make logs ARGS=\"...\"        # (Optional) Set ARGS like \"--follow --tail=100\""
	@echo "  make ps | restart           # Check status or restart containers"
	@echo "  make app                    # Shell into $(APP_SVC) container"
	@echo "  make frontend               # Shell into $(FRONTEND_SVC) container"
	@echo ""
	@echo "  Host quality gates (uv + Python 3.13 + pnpm on the host; see developer guide):"
	@echo ""
	@echo "  make test                   # Run the backend test suite on the host (no docker needed)"
	@echo "  make coverage               # Backend coverage report (informational, not part of make check)"
	@echo "  make integration-test       # PostgreSQL integration suite (requires MIRAMEDIA_TEST_DATABASE_URL)"
	@echo "  make lint | format | format-check | ty  # Backend lint, format, format check, typecheck"
	@echo "  make check                  # Fast local gate (lint, format-check, ty, test, tsc, frontend-test, frontend-lint, screenshots-check, migration-head-audit)"
	@echo "  make check-ci               # Pre-PR CI parity: check + build + OpenAPI drift + integration + Playwright + real smoke (needs MIRAMEDIA_TEST_DATABASE_URL and Chromium)"
	@echo "  make audit                  # Dependency vulnerability scan (pip-audit on locked prod deps + pnpm audit; fails on a finding, but CI only reports a pnpm finding)"
	@echo "  make vendored-check         # Compare vendored subtitle plugins with upstream (weekly in CI)"
	@echo "  make frontend-bootstrap     # Fresh-clone web setup (install + generate)"
	@echo "  make frontend-generate      # Generate web build prerequisites (web 'generate' script)"
	@echo "  make frontend-build         # Generate prerequisites, then build the static export"
	@echo "  make screenshots            # Build and capture the README and docs with Playwright Chromium"
	@echo "  make screenshots-check      # Verify screenshot coverage and version without a browser"
	@echo "  make design-lab             # Open the design lab (design/) on http://127.0.0.1:8098/lab/"
	@echo "  make design-check           # Check every design page with Playwright Chromium"
	@echo "  make tsc                    # Type-check the Next.js frontend"
	@echo "  make frontend-test          # Run the frontend unit tests (vitest, no backend/browser)"
	@echo "  make frontend-e2e           # Playwright browser smoke tests (install Chromium first; see developer guide)"
	@echo "  make frontend-smoke-real    # Real frontend→FastAPI→Postgres smoke (needs Chromium, Postgres, frontend-build)"
	@echo "  make frontend-lint          # Frontend lint + format check (oxlint, oxfmt --check)"
	@echo "  make openapi                # Regenerate web/public/openapi.json and the API client (web/src/lib/api/gen)"
	@echo "  make openapi-json           # Write web/public/openapi.json (bundled into static export)"
	@echo "  make bump VERSION=X.Y.Z     # Set the app version, regenerate OpenAPI and capture screenshots"
	@echo "  make plans-link             # Symlink the shared (untracked) plans/ dir into this worktree"

# Core lifecycle
up:
	$(DC) up -d --build

up-all:
	$(DC) --profile all up -d --build

dev:
	$(DC) up -d --build && $(DC) watch

down:
	$(DC) --profile all down

logs:
	$(DC) logs $(ARGS)

ps:
	$(DC) ps

restart:
	$(DC) restart

# Interactive shells (prefer bash, fallback to sh)
app:
	@$(DC) exec -it $(APP_SVC) bash 2>/dev/null || $(DC) exec -it $(APP_SVC) sh

frontend:
	@$(DC) exec -it $(FRONTEND_SVC) bash 2>/dev/null || $(DC) exec -it $(FRONTEND_SVC) sh

# Write the static OpenAPI spec (web/public/openapi.json) — bundled into the export so the
# backendless GitHub Pages docs site can render the Scalar API reference. CI diffs this
# target's output against the committed file to catch drift.
openapi-json:
	@MIRAMEDIA_LOG_FILE=/tmp/mm.log uv run --python 3.13 python -c "import sys, io, json; buf = io.StringIO(); sys.stdout = buf; from miramedia.main import app; sys.stdout = sys.__stdout__; sys.stdout.write(json.dumps(app.openapi(), indent=2))" > web/public/openapi.json

# Set the app version everywhere. pyproject.toml is the source; the other files are copies.
# Usage: make bump VERSION=1.2.3. Only X.Y.Z is accepted: uv rewrites "v1.2.3" and
# "1.2.3-rc1" to PEP 440 forms, but pnpm and the release tag keep them as typed.
bump:
	@echo "$(VERSION)" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$$' || { echo "Usage: make bump VERSION=X.Y.Z"; exit 1; }
	@uv version --python 3.13 "$(VERSION)"
	@cd web && pnpm pkg set version="$(VERSION)"
	@sed -i.bak -E 's/(MIRAMEDIA_VERSION(:-|=))[0-9.]+/\1$(VERSION)/' docker-compose.yaml docker-compose.synology.yaml .env.example
	@rm docker-compose.yaml.bak docker-compose.synology.yaml.bak .env.example.bak
	@$(MAKE) openapi
	@$(MAKE) screenshots

# Regenerate the frontend API client (Orval fetch functions and types in
# web/src/lib/api/gen/) from web/public/openapi.json, without running the server.
openapi: openapi-json
	@cd web && pnpm run openapi:orval

lint:
	@uv run --python 3.13 ruff check .

format:
	@uv run --python 3.13 ruff format .

format-check:
	@uv run --python 3.13 ruff format --check .

ty:
	@uv run --python 3.13 ty check miramedia

# Writes Next's route type declarations (`next typegen`) without a build. They
# are gitignored, so a bare `tsc --noEmit` on a fresh clone fails without them.
# Assumes dependencies are already installed (see frontend-bootstrap).
frontend-generate:
	@cd web && pnpm run generate

frontend-bootstrap:
	@cd web && pnpm install --frozen-lockfile
	@$(MAKE) frontend-generate

vendored-check:
	@python3 scripts/check_vendored_plugins.py

# Pillow 13.0.0 has no patched release for CVE-2026-137940. MiraMedia uses
# PIL.Image, never ImageMath. Remove this exception with the first fixed release.
audit-python:
	@set -e; requirements=$$(mktemp); trap 'rm -f "$$requirements"' EXIT; \
	uv export --locked --no-dev --format requirements-txt > "$$requirements"; \
	uvx pip-audit@2.10.1 --strict -r "$$requirements" --disable-pip --ignore-vuln CVE-2026-137940

audit: audit-python
	@cd web && pnpm audit --audit-level high

# Fast local gate — run often. Omits the production frontend build, OpenAPI drift
# checks, and PostgreSQL integration suites (see check-ci).
check: lint format-check ty test tsc frontend-test frontend-lint screenshots-check migration-head-audit

# Slower CI-parity gate before opening a PR. Requires MIRAMEDIA_TEST_DATABASE_URL
# for integration-test and a Playwright Chromium install for frontend-e2e.
# Regenerates OpenAPI artifacts; fails if web/public/openapi.json or
# web/src/lib/api/gen drift (run make openapi and commit).
check-ci: check frontend-build
	@$(MAKE) openapi
	@test -z "$$(git status --porcelain -- web/public/openapi.json web/src/lib/api/gen)" \
		|| { echo "OpenAPI artifacts stale — run 'make openapi' and commit the changes." >&2; exit 1; }
	@$(MAKE) integration-test
	@$(MAKE) frontend-e2e
	@$(MAKE) frontend-smoke-real
	@cd web && pnpm run screenshots --verify

# Type-check the Next.js frontend. `pnpm run typecheck` runs `next typegen`
# first; use `pnpm run typecheck:generated` in a path that already ran it.
tsc:
	@cd web && pnpm run typecheck

frontend-build:
	@cd web && pnpm build

screenshots:
	@cd web && pnpm run screenshots

screenshots-check:
	@cd web && pnpm run screenshots:check

# Design lab: mockups drawn from code. See design/README.md.
design-lab:
	@node design/lab/serve.mjs

design-check:
	@node design/lab/check.mjs $(ARGS)

# Frontend unit tests: pure helpers in Node (vitest). No backend, browser or
# generated artifacts required — safe on a bare `pnpm install`.
frontend-test:
	@cd web && pnpm test

# Playwright browser smoke suite. Install Chromium once:
#   cd web && pnpm exec playwright install --with-deps chromium
frontend-e2e:
	@cd web && pnpm run test:e2e

# Real frontend→FastAPI→PostgreSQL smoke (static export served by FastAPI).
# Requires: `make frontend-build`, Chromium (`cd web && pnpm exec playwright install --with-deps chromium`),
# and MIRAMEDIA_TEST_DATABASE_URL pointing at disposable PostgreSQL.
frontend-smoke-real:
	@test -d web/out || { echo "Missing web/out — run 'make frontend-build' first." >&2; exit 1; }
	@cd web && pnpm run test:smoke

frontend-lint:
	@cd web && pnpm run lint && pnpm run format:check

# Run the backend test suite on the host (no docker needed).
test:
	@MIRAMEDIA_LOG_FILE=/dev/null uv run --python 3.13 pytest

# Coverage report (non-gating — informational only, not part of `make check`).
coverage:
	@MIRAMEDIA_LOG_FILE=/dev/null uv run --python 3.13 pytest --cov=miramedia --cov-report=term-missing

# PostgreSQL integration suite — not collected by `make test`.
integration-test:
	@MIRAMEDIA_LOG_FILE=/dev/null uv run --python 3.13 pytest -m integration tests/integration
	@MIRAMEDIA_LOG_FILE=/dev/null uv run --python 3.13 pytest -m postgresql tests/

migration-head-audit:
	@uv run --python 3.13 python scripts/migration_head_audit.py

# plans/ is untracked but lives in the shared .git common dir, so every worktree
# can see the same files via a symlink. Run once per fresh worktree.
plans-link:
	@target="$$(git rev-parse --path-format=absolute --git-common-dir)/plans"; \
	mkdir -p "$$target"; \
	if [ -L plans ] || [ ! -e plans ]; then ln -sfn "$$target" plans; \
	else echo "plans/ exists as a real directory here; move or remove it first" >&2; exit 1; fi
	@echo "plans -> $$(readlink plans)"
