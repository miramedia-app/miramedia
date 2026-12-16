"""Vendored, MIT-licensed Provider-Hub plugins from LavX/bazarr-provider-catalog.

These files are kept verbatim (stdlib plus ``ua-generator``; no subliminal or
Bazarr imports) and wrapped by :mod:`miramedia.subtitles.plugins.adapter`. The upstream license is
in ``LICENSE`` next to this file.

Upstream snapshot (every ``<name>.py`` is ``providers/<name>/provider.py``):

- Repository: https://github.com/LavX/bazarr-provider-catalog
- Commit: 57b93e69c760feab1ed7ae0126e4a84916cbf57e (2026-10-12, PR #180)

``make vendored-check`` (weekly in CI: .github/workflows/vendored-plugins.yml)
reports local edits and newer upstream versions. To refresh, copy the files
from a newer commit unchanged and update the commit above. ``git hash-object <file>`` must match the blob upstream at that commit.
"""

UPSTREAM_REPOSITORY = "https://github.com/LavX/bazarr-provider-catalog"
UPSTREAM_COMMIT = "57b93e69c760feab1ed7ae0126e4a84916cbf57e"
