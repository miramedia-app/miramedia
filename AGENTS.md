Canonical guide: CLAUDE.md — this file mirrors only the must-not-break rules for tools that don't read it.

- Always pass `--python 3.13` to `uv run` (libtorrent cp313 wheel-only).
- Never edit `config.toml` (the live instance config); use `config.example.toml` for examples.
- Commit style: short imperative subject line, no Co-Authored-By or any co-author trailer.
- Release commits (see `81cb7c5`, `83f779a`, `8ab845e`): subject `Release X.Y.Z: <summary>`;
  body of grouped title-case bullet sections (Features / Reliability / Migrations-CI / Tests, etc.,
  only those that apply); mandatory final line `Bump manifests to X.Y.Z (pyproject, uv.lock,
  web/package.json, openapi.json).`; and set the version with `make bump VERSION=X.Y.Z`.
- Version: `pyproject.toml` is the single source. Change it only with `make bump VERSION=X.Y.Z`;
  never edit the copies in `uv.lock`, `web/package.json`, or `web/public/openapi.json` by hand
  (`tests/test_version.py` fails on a mismatch). There is no version env var.
- Run `make openapi` after any API change that affects request/response shapes.
- Document every new feature with a screenshot in the same change. Follow the
  [screenshot guide](web/content/docs/contributing-to-miramedia/documentation.mdx#screenshots).
  Run `make screenshots` (automatic during `make bump`) and include the images and checksum.
- New SQLAlchemy models must be imported in `alembic/env.py` for autogenerate to see them.
- Tests must remain DB-free (no live Postgres required to run the suite).
- Keep personal dev CORS origins in ignored `.env` (`MIRAMEDIA_CORS_URLS`), not in the committed
  `docker-compose.dev.yaml`.

Fast local gate: `make check`. Full command table, architecture, and gotchas in CLAUDE.md.
