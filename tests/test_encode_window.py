from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from miramedia.encode.policy import in_schedule_window


def test_daily_window_and_overnight_wrap() -> None:
    assert in_schedule_window(
        datetime(2026, 1, 1, 3, tzinfo=UTC), "02:00", "06:00", UTC
    )
    assert not in_schedule_window(
        datetime(2026, 1, 1, 7, tzinfo=UTC), "02:00", "06:00", UTC
    )
    assert in_schedule_window(
        datetime(2026, 1, 1, 5, tzinfo=UTC), "22:00", "06:00", UTC
    )
    assert not in_schedule_window(
        datetime(2026, 1, 1, 12, tzinfo=UTC), "22:00", "06:00", UTC
    )


def test_window_uses_configured_timezone() -> None:
    now = datetime(2026, 1, 1, 15, tzinfo=UTC)
    assert in_schedule_window(now, "09:00", "11:00", ZoneInfo("America/New_York"))
    assert not in_schedule_window(now, "09:00", "11:00", UTC)
    assert in_schedule_window(now, "", "", UTC)


def test_equal_window_times_are_a_whole_day() -> None:
    for hour in (0, 5, 6, 23):
        now = datetime(2026, 1, 1, hour, tzinfo=UTC)
        assert in_schedule_window(now, "06:00", "06:00", UTC)
