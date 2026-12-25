"""Vendored, MIT-licensed Provider-Hub plugins from LavX/bazarr-provider-catalog.

These files are kept verbatim (stdlib plus ``ua-generator``; no subliminal or
Bazarr imports) and wrapped by :mod:`miramedia.subtitles.plugins.adapter`. The upstream license is
in ``LICENSE`` next to this file.

Upstream snapshot (every ``<name>.py`` is ``providers/<name>/provider.py``):

- Repository: https://github.com/LavX/bazarr-provider-catalog
- Commit: 75a7a57d5d5208ad639865d2d0f7dab40434fec2

``make vendored-check`` (weekly in CI: .github/workflows/vendored-plugins.yml)
reports local edits and newer upstream versions. To refresh, copy the files
from a newer commit unchanged and update the commit above. ``git hash-object <file>`` must match the blob upstream at that commit.
"""

UPSTREAM_REPOSITORY = "https://github.com/LavX/bazarr-provider-catalog"
UPSTREAM_COMMIT = "75a7a57d5d5208ad639865d2d0f7dab40434fec2"
