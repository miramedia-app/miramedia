"""Tests for watchlists/playback/streams feature flag gates."""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi import HTTPException

from miramedia.config import MiraMediaConfig
from miramedia.playback.dependencies import require_continue_watching_enabled
from miramedia.streams.dependencies import (
    require_stream_or_download_enabled,
    require_streaming_enabled,
)
from miramedia.watchlists.dependencies import (
    require_custom_lists_enabled,
    require_upcoming_enabled,
    require_watch_next_enabled,
    require_watchlists_enabled,
)


@pytest.fixture(autouse=True)
def _restore_feature_config() -> Generator[None]:
    cfg = MiraMediaConfig().watchlists
    native = cfg.native
    playback = MiraMediaConfig().playback
    streams = MiraMediaConfig().streams
    original = (
        cfg.auto_remove_watched,
        cfg.max_lists_per_user,
        cfg.max_items_per_list,
        native.enabled,
        native.custom_lists,
        native.watch_next,
        native.watch_next_include_specials,
        native.upcoming,
        native.upcoming_default_past_days,
        native.upcoming_default_future_days,
        playback.continue_watching,
        streams.enabled,
        streams.downloads,
    )
    yield
    (
        cfg.auto_remove_watched,
        cfg.max_lists_per_user,
        cfg.max_items_per_list,
        native.enabled,
        native.custom_lists,
        native.watch_next,
        native.watch_next_include_specials,
        native.upcoming,
        native.upcoming_default_past_days,
        native.upcoming_default_future_days,
        playback.continue_watching,
        streams.enabled,
        streams.downloads,
    ) = original


def test_require_watchlists_enabled_raises_503_when_disabled() -> None:
    MiraMediaConfig().watchlists.native.enabled = False

    with pytest.raises(HTTPException) as exc_info:
        require_watchlists_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Watchlists feature is disabled"


def test_require_watchlists_enabled_passes_when_enabled() -> None:
    MiraMediaConfig().watchlists.native.enabled = True

    require_watchlists_enabled()  # should not raise


def test_require_custom_lists_enabled_raises_when_flag_off() -> None:
    MiraMediaConfig().watchlists.native.enabled = True
    MiraMediaConfig().watchlists.native.custom_lists = False

    with pytest.raises(HTTPException) as exc_info:
        require_custom_lists_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Custom lists feature is disabled"


def test_require_watch_next_enabled_raises_when_flag_off() -> None:
    MiraMediaConfig().watchlists.native.enabled = True
    MiraMediaConfig().watchlists.native.watch_next = False

    with pytest.raises(HTTPException) as exc_info:
        require_watch_next_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Watch Next feature is disabled"


def test_require_watch_next_enabled_raises_when_master_off() -> None:
    MiraMediaConfig().watchlists.native.enabled = False
    MiraMediaConfig().watchlists.native.watch_next = True

    with pytest.raises(HTTPException) as exc_info:
        require_watch_next_enabled()

    assert exc_info.value.status_code == 503


def test_require_upcoming_enabled_raises_when_flag_off() -> None:
    MiraMediaConfig().watchlists.native.enabled = True
    MiraMediaConfig().watchlists.native.upcoming = False

    with pytest.raises(HTTPException) as exc_info:
        require_upcoming_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Upcoming feature is disabled"


def test_derived_flags_follow_master_and_subflags() -> None:
    cfg = MiraMediaConfig().watchlists
    cfg.native.enabled = True
    cfg.native.custom_lists = True
    cfg.native.watch_next = True
    cfg.native.upcoming = False
    assert cfg.custom_lists_enabled is True
    assert cfg.watch_next_enabled is True
    assert cfg.upcoming_enabled is False

    cfg.native.enabled = False
    assert cfg.custom_lists_enabled is False
    assert cfg.watch_next_enabled is False
    assert cfg.upcoming_enabled is False


def test_require_continue_watching_enabled_raises_when_flag_off() -> None:
    MiraMediaConfig().playback.continue_watching = False

    with pytest.raises(HTTPException) as exc_info:
        require_continue_watching_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Continue Watching feature is disabled"


def test_require_continue_watching_enabled_passes_when_enabled() -> None:
    MiraMediaConfig().playback.continue_watching = True

    require_continue_watching_enabled()  # should not raise


def test_require_streaming_enabled_raises_when_flag_off() -> None:
    MiraMediaConfig().streams.enabled = False

    with pytest.raises(HTTPException) as exc_info:
        require_streaming_enabled()

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Streaming feature is disabled"


def test_require_streaming_enabled_passes_when_enabled() -> None:
    MiraMediaConfig().streams.enabled = True

    require_streaming_enabled()  # should not raise


def test_direct_file_gate_checks_downloads_flag_for_download_requests() -> None:
    MiraMediaConfig().streams.downloads = False
    MiraMediaConfig().streams.enabled = True

    require_stream_or_download_enabled(False)  # streaming request, should not raise

    with pytest.raises(HTTPException) as exc_info:
        require_stream_or_download_enabled(True)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Downloads feature is disabled"


def test_direct_file_gate_is_independent_of_streaming_flag() -> None:
    MiraMediaConfig().streams.enabled = False
    MiraMediaConfig().streams.downloads = True

    require_stream_or_download_enabled(True)  # downloads on, should not raise

    with pytest.raises(HTTPException) as exc_info:
        require_stream_or_download_enabled(False)  # streaming off

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Streaming feature is disabled"


def test_limits_have_a_technical_maximum() -> None:
    from miramedia.watchlists.config import NativeWatchlistsConfig, WatchlistsConfig

    assert WatchlistsConfig().effective_max_lists_per_user == 500
    assert WatchlistsConfig().effective_max_items_per_list == 10_000
    assert WatchlistsConfig(max_items_per_list=50).effective_max_items_per_list == 50
    # An old configuration with an out-of-range value must not stop the start.
    assert WatchlistsConfig(max_items_per_list=99_999).max_items_per_list == 10_000
    assert WatchlistsConfig(max_lists_per_user=-1).effective_max_lists_per_user == 500
    native = NativeWatchlistsConfig(
        upcoming_default_past_days=-5, upcoming_default_future_days=9_999
    )
    assert native.upcoming_default_past_days == 0
    assert native.upcoming_default_future_days == 183
