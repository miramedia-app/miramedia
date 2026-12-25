"""Regression tests: metadata errors are raised, and they leak no URLs or API keys."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import HTTPError
from requests.exceptions import Timeout as RequestsTimeout
from requests.models import Response

from miramedia.exceptions import MetadataProviderUnavailableError, NotFoundError
from miramedia.metadata.backends.native import NativeMetadataProvider
from miramedia.metadata.backends.tmdb import TmdbMetadataProvider
from miramedia.metadata.utils import reraise_provider_unreachable
from miramedia.notifications.manager import notification_manager

_SENTINEL = "SENTINEL_TMDB_API_KEY_MUST_NOT_APPEAR_X7K9Q2"


def _marker_url(path: str = "/3/tv/123") -> str:
    return f"https://api.themoviedb.org{path}?api_key={_SENTINEL}&language=en"


def _http_error_with_marker() -> HTTPError:
    url = _marker_url()
    response = Response()
    response.status_code = 401
    response.url = url
    return HTTPError(
        f"401 Client Error: Unauthorized for url: {url}", response=response
    )


def _connection_error_with_marker() -> RequestsConnectionError:
    return RequestsConnectionError(
        "HTTPSConnectionPool(host='api.themoviedb.org', port=443): "
        f"Max retries exceeded with url: {_marker_url()}"
    )


def _timeout_with_nested_marker() -> RequestsTimeout:
    inner = _connection_error_with_marker()
    outer = RequestsTimeout(
        f"Read timed out. (read timeout=30) url: {_marker_url('/3/movie/99')}"
    )
    outer.__cause__ = inner
    return outer


def _combined_formatted_logs(records: list[logging.LogRecord]) -> str:
    formatter = logging.Formatter(
        "%(levelname)s:%(name)s:%(message)s",
    )
    chunks: list[str] = []
    for record in records:
        chunks.append(formatter.format(record))
        if record.exc_info:
            chunks.append(
                "".join(traceback.format_exception(*record.exc_info)),
            )
    return "\n".join(chunks)


def _assert_no_marker(text: str) -> None:
    assert _SENTINEL not in text
    assert _marker_url() not in text
    assert f"api_key={_SENTINEL}" not in text


@pytest.fixture
def tmdb_provider(monkeypatch: pytest.MonkeyPatch) -> TmdbMetadataProvider:
    send_calls: list[tuple[str, str]] = []

    def record_send(title: str, message: str) -> None:
        send_calls.append((title, message))

    monkeypatch.setattr(
        "miramedia.metadata.backends.tmdb.notification_manager.send_notification",
        record_send,
    )
    monkeypatch.setattr(
        "miramedia.metadata.backends.tmdb.tmdbsimple.API_KEY",
        "configured-key-not-used-in-tests",
    )

    provider = TmdbMetadataProvider.__new__(TmdbMetadataProvider)
    provider.primary_languages = []
    provider.default_language = "en"
    provider.storage_path = MagicMock()
    provider._send_calls = send_calls  # type: ignore[attr-defined]
    return provider


def _boom_on_method(method_name: str, exc: BaseException) -> type:
    class _Boom:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __getattr__(self, name: str) -> Callable[..., Any]:
            if name == method_name:

                def _raise(*_a: object, **_k: object) -> None:
                    raise exc

                return _raise
            msg = f"unexpected attribute {name}"
            raise AttributeError(msg)

    return _Boom


_HANDLER_CASES: list[dict[str, Any]] = [
    {
        "handler_id": "show_metadata",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.TV",
        "method": "info",
        "invoke": lambda p: p._TmdbMetadataProvider__get_show_metadata(123),
        "detail": "show metadata for ID 123",
    },
    {
        "handler_id": "show_external_ids",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.TV",
        "method": "external_ids",
        "invoke": lambda p: p._TmdbMetadataProvider__get_show_external_ids(123),
        "detail": "show external IDs for ID 123",
    },
    {
        "handler_id": "season_metadata",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.TV_Seasons",
        "method": "info",
        "invoke": lambda p: p._TmdbMetadataProvider__get_season_metadata(1, 2),
        "detail": "season 2 metadata for show ID 1",
    },
    {
        "handler_id": "search_tv",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Search",
        "method": "tv",
        "invoke": lambda p: p._TmdbMetadataProvider__search_tv("query", 1),
        "detail": "search TV shows",
    },
    {
        "handler_id": "trending_tv",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Trending",
        "method": "info",
        "invoke": lambda p: p._TmdbMetadataProvider__get_trending_tv(),
        "detail": "trending TV",
    },
    {
        "handler_id": "movie_metadata",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Movies",
        "method": "info",
        "invoke": lambda p: p._TmdbMetadataProvider__get_movie_metadata(456),
        "detail": "movie metadata for ID 456",
    },
    {
        "handler_id": "movie_external_ids",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Movies",
        "method": "external_ids",
        "invoke": lambda p: p._TmdbMetadataProvider__get_movie_external_ids(456),
        "detail": "movie external IDs for ID 456",
    },
    {
        "handler_id": "search_movie",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Search",
        "method": "movie",
        "invoke": lambda p: p._TmdbMetadataProvider__search_movie("query", 1),
        "detail": "search movies",
    },
    {
        "handler_id": "trending_movies",
        "patch": "miramedia.metadata.backends.tmdb.tmdbsimple.Trending",
        "method": "info",
        "invoke": lambda p: p._TmdbMetadataProvider__get_trending_movies(),
        "detail": "trending movies",
    },
]


@pytest.mark.parametrize(
    "case",
    _HANDLER_CASES,
    ids=[c["handler_id"] for c in _HANDLER_CASES],
)
@pytest.mark.parametrize(
    "exc_factory",
    [
        _http_error_with_marker,
        _connection_error_with_marker,
        _timeout_with_nested_marker,
    ],
    ids=["http_error", "connection_error", "timeout_nested"],
)
def test_tmdb_notification_handlers_redact_sensitive_data(
    monkeypatch: pytest.MonkeyPatch,
    tmdb_provider: TmdbMetadataProvider,
    case: dict[str, Any],
    exc_factory: Callable[[], BaseException],
    caplog: pytest.LogCaptureFixture,
) -> None:
    exc = exc_factory()
    boom = _boom_on_method(case["method"], exc)
    monkeypatch.setattr(case["patch"], boom)

    with caplog.at_level(logging.ERROR, logger="miramedia.metadata.backends.tmdb"):
        with pytest.raises((MetadataProviderUnavailableError, RuntimeError)):
            case["invoke"](tmdb_provider)

    logs = _combined_formatted_logs(caplog.records)
    _assert_no_marker(logs)

    send_calls: list[tuple[str, str]] = tmdb_provider._send_calls  # type: ignore[attr-defined]
    assert len(send_calls) == 1
    title, message = send_calls[0]
    assert title == "TMDB API Error"
    _assert_no_marker(message)
    assert case["detail"] in message
    assert type(exc).__name__ in message or "HTTP" in message


def test_notification_delivery_failure_does_not_log_tmdb_request_secrets(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    exc = _http_error_with_marker()
    monkeypatch.setattr(
        "miramedia.metadata.backends.tmdb.tmdbsimple.TV",
        _boom_on_method("info", exc),
    )

    class _RaisingProvider:
        def send_notification(self, _notification: object) -> bool:
            msg = "downstream notifier failed"
            raise RuntimeError(msg)

    monkeypatch.setattr(
        notification_manager, "providers", [_RaisingProvider()], raising=False
    )

    notification_manager._recent_sends.clear()
    notification_manager._suppressed_counts.clear()

    provider = TmdbMetadataProvider.__new__(TmdbMetadataProvider)
    provider.primary_languages = []
    provider.default_language = "en"

    with caplog.at_level(logging.WARNING):
        with pytest.raises(MetadataProviderUnavailableError) as raised:
            provider._TmdbMetadataProvider__get_show_metadata(123)

    notify_logs = _combined_formatted_logs(
        [
            record
            for record in caplog.records
            if record.name == "miramedia.notifications.manager"
        ],
    )
    _assert_no_marker(notify_logs)
    tmdb_logs = _combined_formatted_logs(
        [
            record
            for record in caplog.records
            if record.name == "miramedia.metadata.backends.tmdb"
        ],
    )
    _assert_no_marker(tmdb_logs)
    assert "RuntimeError" in notify_logs
    assert "downstream notifier failed" not in notify_logs

    formatted_tb = "".join(
        traceback.format_exception(
            type(raised.value),
            raised.value,
            raised.value.__traceback__,
        ),
    )
    _assert_no_marker(formatted_tb)


def test_get_show_metadata_public_path_traceback_redacts_marker(
    monkeypatch: pytest.MonkeyPatch,
    tmdb_provider: TmdbMetadataProvider,
) -> None:
    exc = _http_error_with_marker()
    monkeypatch.setattr(
        "miramedia.metadata.backends.tmdb.tmdbsimple.TV",
        _boom_on_method("info", exc),
    )

    with pytest.raises((MetadataProviderUnavailableError, RuntimeError)) as exc_info:
        tmdb_provider.get_show_metadata("123", language="en")

    formatted_tb = "".join(
        traceback.format_exception(
            type(exc_info.value),
            exc_info.value,
            exc_info.value.__traceback__,
        ),
    )
    _assert_no_marker(formatted_tb)
    assert formatted_tb.strip()


def test_reraise_provider_unreachable_logs_safe_class_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    exc = _connection_error_with_marker()

    @reraise_provider_unreachable
    def _wrapped() -> None:
        raise exc

    with caplog.at_level(logging.WARNING, logger="miramedia.metadata.utils"):
        with pytest.raises(MetadataProviderUnavailableError) as raised:
            _wrapped()

    formatted_tb = "".join(
        traceback.format_exception(
            type(raised.value),
            raised.value,
            raised.value.__traceback__,
        ),
    )
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__ is True
    _assert_no_marker(formatted_tb)
    logs = _combined_formatted_logs(caplog.records)
    _assert_no_marker(logs)
    assert "ConnectionError" in logs


def test_reraise_provider_unreachable_preserves_non_unreachable_errors() -> None:
    exc = RuntimeError(f"logic bug with {_SENTINEL}")

    @reraise_provider_unreachable
    def _wrapped() -> None:
        raise exc

    with pytest.raises(RuntimeError, match="logic bug"):
        _wrapped()


def test_search_show_unreachable_becomes_metadata_provider_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    tmdb_provider: TmdbMetadataProvider,
) -> None:
    exc = _timeout_with_nested_marker()
    monkeypatch.setattr(
        "miramedia.metadata.backends.tmdb.tmdbsimple.Trending",
        _boom_on_method("info", exc),
    )

    with pytest.raises(MetadataProviderUnavailableError):
        tmdb_provider.search_show(query=None)


@pytest.mark.parametrize("answer", [{}, {"meta": None}, {"meta": {}}])
def test_native_movie_without_a_name_is_an_error(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]
) -> None:
    provider = NativeMetadataProvider.__new__(NativeMetadataProvider)
    monkeypatch.setattr(provider, "_cinemeta_get", lambda _path: answer)

    with pytest.raises(NotFoundError):
        provider.get_movie_metadata("tt0000001")
