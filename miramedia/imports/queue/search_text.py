"""Search text for the import queue index.

Matching mirrors the browser's former ``importSearchMatch``: the query is
trimmed with ECMAScript ``String.prototype.trim`` semantics and lowercased with
locale-independent ``toLowerCase``; each searchable field is lowercased (never
trimmed) and stored separately so a needle cannot match across two fields.
Python 3.13 ``str.lower()`` matches ``toLowerCase`` on the shared corpus in
``tests/fixtures/import_queue_search_cases.json``; recheck it after a Python
or Unicode upgrade. Do not switch to ``casefold``, SQL ``lower``/``ILIKE`` or
Unicode normalization: each changes which rows match.
"""

from __future__ import annotations

from miramedia.imports.schemas import (
    IntegrityImportItem,
    MediaImportItem,
    ScanImportItem,
    TorrentImportItem,
)
from miramedia.search_text import ecma_trim


def search_needle(q: str | None) -> str | None:
    """Folded substring needle for ``q``; ``None`` when there is no text filter."""
    trimmed = ecma_trim(q)
    return trimmed.lower() if trimmed else None


def search_fields(
    item: TorrentImportItem | ScanImportItem | MediaImportItem | IntegrityImportItem,
) -> list[str]:
    """The two folded searchable fields of one queue item, in fixed order."""
    if item.kind == "torrent":
        media = item.entry.media
        first, second = item.entry.torrent_title, media.media_name if media else ""
    elif item.kind == "media":
        first, second = item.media_name, item.torrent_title
    elif item.kind == "integrity":
        first, second = item.mismatch.media_title, item.mismatch.path or ""
    else:
        first, second = item.result.detected_name, item.result.directory
    return [first.lower(), second.lower()]
