from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

from miramedia.logging import redact_log_text
from miramedia.upcoming.ics import calendar_etag, render_calendar
from miramedia.upcoming.schemas import UpcomingItem

_NOW = datetime(2026, 10, 1, 17, 30, tzinfo=UTC)


def _item(title: str) -> UpcomingItem:
    return UpcomingItem(
        media_type="movie",
        id=uuid4(),
        title=title,
        date=date(2026, 12, 31),
        poster_id=uuid4(),
    )


def test_event_is_all_day_with_a_stable_id() -> None:
    item = _item("Nosferatu")
    text = render_calendar([item], now=_NOW)
    assert text.startswith("BEGIN:VCALENDAR\r\n")
    assert text.endswith("END:VEVENT\r\nEND:VCALENDAR\r\n")
    assert f"UID:movie-{item.id}@miramedia\r\n" in text
    assert "DTSTAMP:20261001T173000Z\r\n" in text
    assert "DTSTART;VALUE=DATE:20261231\r\n" in text
    assert "DTEND;VALUE=DATE:20270101\r\n" in text


def test_a_title_cannot_add_lines_and_long_lines_fold() -> None:
    title = "A\\B\r\nEND:VCALENDAR\x07 " + "映画" * 40
    text = render_calendar([_item(title)], now=_NOW)
    lines = text.split("\r\n")
    assert all(len(line.encode()) <= 75 for line in lines)
    assert lines.count("END:VCALENDAR") == 1
    unfolded = text.replace("\r\n ", "")
    assert f"SUMMARY:A\\\\B\\nEND:VCALENDAR {'映画' * 40}\r\n" in unfolded


def test_etag_changes_only_with_the_items() -> None:
    item = _item("Nosferatu")
    moved = item.model_copy(update={"date": date(2027, 1, 2)})
    assert calendar_etag([item]) == calendar_etag([item])
    assert calendar_etag([item]) != calendar_etag([moved])


def test_logs_never_have_the_secret() -> None:
    secret = "mmcal_ab-CD_12efGH34ijKL56mnOP78qrST"
    for line in (
        f'127.0.0.1 - "GET /api/v1/calendar/feed/{secret}.ics HTTP/1.1" 200',
        f"https://cinema.example.org/api/v1/calendar/feed/{secret}.ics",
    ):
        assert "12efGH" not in redact_log_text(line)
