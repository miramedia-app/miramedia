# Contributing to MiraMedia

First off, thank you for considering contributing to MiraMedia.

## Why

Following this guide helps me merge your PRs faster, prevents unnecessary back-and-forth and wasted effort.

## How to suggest a feature or enhancement

Open an issue which describes the feature you would like to
see, why you need it, and how it should work.
There we can discuss its scope and implementation.

## Before you open a PR

- Install `uv`, Python 3.13, and `pnpm`. Always pass `--python 3.13` to `uv run`.
- On a fresh clone, run `make frontend-bootstrap` once.
- Include a guide and a screenshot for each new feature, including changes to an existing screen.
  Follow the [screenshot guide](web/content/docs/contributing-to-miramedia/documentation.mdx#screenshots).
  Run `make screenshots` and include the changed images and `web/content/screenshots.sha256`.
- Run `make check` before every push. Run `make check-ci` when PostgreSQL and Chromium are available.
- Keep the default test suite DB-free. PostgreSQL tests run through `make integration-test`.
- After an API request or response shape change, run `make openapi` and commit the generated files.
- Import each new SQLAlchemy model in `alembic/env.py`.
- Never commit `config.toml`; use `config.example.toml` for examples.
- Use synthetic data in indexer fixtures. Replace real download identifiers, tracker URLs and contact details before you commit.
- Check the email address Git publishes with `git config user.email`. To keep your address private, set your [GitHub no-reply address](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address) for this repository with `git config --local user.email` followed by that address.
- Do not change the version in a PR. The maintainer sets it with `make bump VERSION=X.Y.Z` at release time.
- Use a short, imperative commit subject.

Full details: the Developer Guide in the docs (`web/content/docs/contributing-to-miramedia/developer-guide.mdx`).

## How to contribute

Generally, if you have any questions or need help on the implementation side of MiraMedia,
just ask in the issue, or in a draft PR.

Also, see the contribution guide in the docs for information on how to setup the dev environment:
https://miramedia-app.github.io/miramedia/

### For something that is a one or two line fix:

Make the change, and open a PR with a short description of what you changed and why.

### For something that is bigger than a one or two line fix:

Explain why you are making the change.
Be sure to give a rough overview on how your implementation works, and maybe any design decisions you made.
Also include any relevant limitations or trade-offs you made.

It's best to also open an issue first to discuss larger changes before you start working on them.
