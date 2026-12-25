"""RFC 5545 text of the upcoming list."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta

from miramedia.upcoming.schemas import UpcomingItem

_LINE_BYTES = 75
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _CONTROL.sub("", value).replace("\\", "\\\\")
    return value.replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> Iterator[str]:
    """Lines of at most 75 bytes. A fold never cuts a character."""
    part, size = "", 0
    for char in line:
        width = len(char.encode())
        if size + width > _LINE_BYTES:
            yield part
            part, size = " ", 1
        part += char
        size += width
    yield part


def _uid(item: UpcomingItem) -> str:
    return f"{item.media_type}-{item.id}@miramedia"


def calendar_etag(items: Sequence[UpcomingItem]) -> str:
    facts = "\n".join(f"{_uid(i)} {i.date} {i.title}" for i in items)
    return f'W/"{hashlib.sha256(facts.encode()).hexdigest()[:32]}"'


def render_calendar(items: Sequence[UpcomingItem], *, now: datetime) -> str:
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//MiraMedia//Upcoming//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:MiraMedia Upcoming",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for item in items:
        # All-day events: a time would move a title to another day in some zones.
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_uid(item)}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{item.date:%Y%m%d}",
            f"DTEND;VALUE=DATE:{item.date + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_text(item.title)}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(f"{part}\r\n" for line in lines for part in _fold(line))
