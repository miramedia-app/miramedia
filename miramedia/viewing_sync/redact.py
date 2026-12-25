"""Redact secrets from viewing-sync log and persisted error text."""

from __future__ import annotations

import re

# Names and values can be quoted, also with escaped quotes (header, JSON or repr text).
_TOKEN_PATTERNS = (
    # A credential can have more than one word, so the rest of the line goes. The
    # Jellyfin scheme also occurs without the header name, in HTTP client errors.
    re.compile(
        r"(?i)(authorization[\\\"']*\s*[:=]\s*|\bmediabrowser\s+(?=\w+=))[^\r\n]+"
    ),
    re.compile(
        r"(?i)((?:api[_-]?key|token)[\\\"']*\s*[:=]\s*)"
        r"(?:\\*\"[^\"\r\n]*\"?\S*|\\*'[^'\r\n]*'?\S*|\S+)"
    ),
)


def redact_secret_text(text: str, *, api_key: str = "") -> str:
    # The known key goes first: a pattern can cut it and leave the rest behind.
    redacted = text.replace(api_key, "***") if api_key else text
    for pattern in _TOKEN_PATTERNS:
        redacted = pattern.sub(r"\1***", redacted)
    return redacted
