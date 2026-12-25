"""Release age in whole days. ``None`` means that the provider gives no date.

An unknown age must stay ``None``: 0 means "today" and earns the full recency
bonus.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime

_AGO_RE = re.compile(
    r"\b(an?|\d+(?:\.\d+)?)\s*(minute|min|hour|day|week|month|year)s?\b",
    re.IGNORECASE,
)
_UNIT_DAYS = {
    "minute": 1 / 1440,
    "min": 1 / 1440,
    "hour": 1 / 24,
    "day": 1,
    "week": 7,
    "month": 30,
    "year": 365,
}
_FIXED_LABELS = {"just now": 0, "now": 0, "today": 0, "yesterday": 1, "last month": 30}


def age_from_datetime(published: datetime) -> int:
    """Whole days since ``published``. A naive value is UTC; a future one is 0."""
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    return max(0, (datetime.now(UTC) - published).days)


def age_from_date(published: date, *, now: datetime | None = None) -> int:
    """Whole calendar days in UTC since ``published``."""
    return max(0, ((now or datetime.now(UTC)).date() - published).days)


def age_from_unix(seconds: object) -> int | None:
    """Age from a Unix time in seconds, as a number or as text."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float, str)):
        return None
    try:
        value = float(seconds)
        if value <= 0:
            return None
        return age_from_datetime(datetime.fromtimestamp(value, tz=UTC))
    except (OverflowError, OSError, ValueError):
        return None


def age_from_rfc822(value: object) -> int | None:
    """Age from an RSS ``pubDate`` or a newznab ``usenetdate``."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return age_from_datetime(parsedate_to_datetime(value))
    except (TypeError, ValueError, OverflowError):
        return None


def age_from_iso(value: object) -> int | None:
    """Age from an ISO 8601 date or time."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return age_from_datetime(datetime.fromisoformat(value.strip()))
    except (ValueError, OverflowError):
        return None


def age_from_label(text: str) -> int | None:
    """Age from a label such as ``2.3 days ago``, ``Yesterday``, or ``1 Year+``."""
    label = " ".join(text.split()).lower()
    if label in _FIXED_LABELS:
        return _FIXED_LABELS[label]
    match = _AGO_RE.search(label)
    if match is None:
        return None
    count = 1.0 if match.group(1) in ("a", "an") else float(match.group(1))
    return int(count * _UNIT_DAYS[match.group(2)])
