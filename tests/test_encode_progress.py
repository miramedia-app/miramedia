from miramedia.encode.ffmpeg import parse_progress_line


def _merge_progress_lines(lines: list[str], duration_ms: int | None) -> dict:
    state: dict = {}
    for line in lines:
        parsed = parse_progress_line(line, duration_ms)
        if parsed:
            state = {**state, **parsed}
    return state


def test_parse_progress_values_and_end_marker() -> None:
    duration_ms = 10_000
    expected = {"out_time_ms": 5_000, "percent": 50.0}
    assert parse_progress_line("out_time_ms=5000000", duration_ms) == expected
    assert parse_progress_line("out_time_us=5000000", duration_ms) == expected
    assert parse_progress_line("fps=24.5", None) == {"fps": "24.5"}
    assert parse_progress_line("progress=end", 1000) == {"percent": 100.0}
    assert parse_progress_line("other=x", 1000) == {}


def test_parse_progress_ffmpeg_emission_order_us_then_ms() -> None:
    """out_time_us then out_time_ms carry the same microsecond PTS."""
    lines = ["out_time_us=5000000", "out_time_ms=5000000"]
    assert _merge_progress_lines(lines, 10_000) == {
        "out_time_ms": 5_000,
        "percent": 50.0,
    }


def test_parse_progress_omits_percent_without_duration() -> None:
    assert parse_progress_line("out_time_us=5000000", None) == {"out_time_ms": 5_000}
    assert parse_progress_line("out_time_ms=5000000", 0) == {"out_time_ms": 5_000}


def test_parse_progress_ignores_invalid_timestamp() -> None:
    assert parse_progress_line("out_time_us=not-a-number", 10_000) == {}
    assert parse_progress_line("out_time_ms=", 10_000) == {}
