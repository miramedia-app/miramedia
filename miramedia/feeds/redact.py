"""Redact feed URLs and GUIDs before persist/log (design 385 I9)."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlencode, urlparse, urlunparse

_SENSITIVE_QUERY_KEYS = frozenset(
    {"apikey", "api_key", "passkey", "auth", "token", "key"}
)

# An opaque provider ID has none of these. A URL (encoded or not) or a magnet has.
_URL_CHARACTERS = re.compile(r"[/?=%]")


# Length of ``feed_item.provider_guid``.
_MAX_GUID_CHARS = 512


def _fingerprint(value: str) -> str:
    return f"sha256:{hashlib.sha256(value.encode()).hexdigest()}"


def redact_provider_guid(guid: str) -> str:
    """Return a stable GUID that fits its column and holds no URL.

    A URL can hold a passkey.
    """
    if len(guid) > _MAX_GUID_CHARS or _URL_CHARACTERS.search(guid):
        return _fingerprint(guid)
    return guid


def redact_download_url(url: str) -> str:
    """Keep the scheme and host; replace the rest with a fingerprint for dedup.

    A passkey can be in any path segment or query parameter. The fingerprint
    ignores userinfo and known key parameters, so a new key is not a new item.
    """
    if not url:
        return ""
    if url.startswith("magnet:"):
        from miramedia.torrents.fetch import _redact_torrent_url

        return _redact_torrent_url(url)
    try:
        parsed = urlparse(url)
    except ValueError:
        return "<redacted>"
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "<redacted>"
    query_pairs = []
    if parsed.query:
        from urllib.parse import parse_qsl

        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key.lower() in _SENSITIVE_QUERY_KEYS:
                query_pairs.append((key, "<redacted>"))
            else:
                query_pairs.append((key, value))
    redacted_query = urlencode(query_pairs)
    safe_netloc = parsed.netloc.rsplit("@", 1)[-1]
    item_url = urlunparse(
        (
            parsed.scheme,
            safe_netloc,
            parsed.path or "/",
            parsed.params,
            redacted_query,
            "",
        )
    )
    return f"{parsed.scheme}://{safe_netloc}/{_fingerprint(item_url)}"
