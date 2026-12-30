"""Movie acquisition explanation route, parity, and slot behavior."""

from __future__ import annotations

import asyncio
import copy
import logging
import uuid
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx2
import pytest
from fastapi import Request

from miramedia.auth.token_scopes import TOKEN_SCOPE_SESSION
from miramedia.exceptions import NotFoundError
from miramedia.indexers.explanation import (
    ExplanationDisconnectedError,
    ExplanationTimeoutError,
    reset_explanation_slots,
    supervise_explanation,
    try_acquire_explanation_slot,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring_observer import (
    DISPLAY_NAME_LIMIT,
    ScoringDecisionObserver,
)
from miramedia.movies.schemas import Movie
from miramedia.movies.service import MovieService
from tests.fakes.repositories import make_movie

PATH = "/api/v1/torrents/acquisition-explanations"
_FRAGMENT = "ZQSECRET"


@pytest.fixture(autouse=True)
def _clear_explanation_slots() -> Iterator[None]:
    reset_explanation_slots()
    yield
    reset_explanation_slots()


def _result(title: str, **kwargs: object) -> IndexerQueryResult:
    data: dict[str, object] = {
        "title": title,
        "download_url": "magnet:?xt=urn:btih:" + ("ab" * 20),
        "seeders": 10,
        "flags": [],
        "size": 2_000_000_000,
        "usenet": False,
        "age": 1,
        "indexer": "indexer",
    }
    data.update(kwargs)
    return IndexerQueryResult(**data)


def _body(media_id: uuid.UUID, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {"context": "movie", "media_id": str(media_id)}
    payload.update(extra)
    return payload


def _install_config(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> None:
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import IndexerConfig

    config = MiraMediaConfig()
    config.indexers = IndexerConfig(**overrides)
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)


def _install_release(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _release(_db: object) -> None:
        return None

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        _release,
    )


class _NoMutation:
    """Raises when a forbidden side effect is invoked."""

    def download_and_link(self, *_args: object, **_kwargs: object) -> None:
        msg = "download_and_link"
        raise AssertionError(msg)

    def auto_download_missing_movies(self, *_args: object, **_kwargs: object) -> None:
        msg = "auto_download_missing_movies"
        raise AssertionError(msg)

    def delete_movie(self, *_args: object, **_kwargs: object) -> None:
        msg = "delete_movie"
        raise AssertionError(msg)

    def update_settings(self, *_args: object, **_kwargs: object) -> None:
        msg = "update_settings"
        raise AssertionError(msg)


class _Movies:
    def __init__(self, movie: Movie) -> None:
        self.db = object()
        self.movie = movie
        self.lookups = 0

    async def get_movie_by_id(self, movie_id: object) -> Movie:
        self.lookups += 1
        if movie_id != self.movie.id:
            raise NotFoundError
        return self.movie


class _Indexers:
    def __init__(
        self,
        rows: list[IndexerQueryResult],
        *,
        allow_search: bool = False,
    ) -> None:
        self.rows = rows
        self.allow_search = allow_search
        self.search_calls = 0
        self.movie_calls = 0

    async def search(self, **_kwargs: object) -> list[IndexerQueryResult]:
        self.search_calls += 1
        if not self.allow_search:
            msg = "search"
            raise AssertionError(msg)
        return []

    async def search_movie(
        self,
        movie: object,  # noqa: ARG002 — callers pass this by keyword
    ) -> list[IndexerQueryResult]:
        self.movie_calls += 1
        return list(self.rows)


def _service(
    movie: Movie, rows: list[IndexerQueryResult]
) -> tuple[MovieService, _Movies, _Indexers]:
    movies = _Movies(movie)
    indexers = _Indexers(rows)
    service = MovieService(
        movies,  # type: ignore[arg-type]
        _NoMutation(),  # type: ignore[arg-type]
        indexers,  # type: ignore[arg-type]
        _NoMutation(),  # type: ignore[arg-type]
    )
    return service, movies, indexers


def _user(user_id: uuid.UUID | None = None) -> Any:
    account = MagicMock()
    account.id = user_id or uuid.uuid4()
    account.is_active = True
    account.is_verified = True
    account.is_superuser = True
    return account


class _AppClient:
    """Sync caller for one ASGI app. This does not run the app lifespan."""

    def __init__(self, app: object) -> None:
        self._app = app

    def post(
        self,
        path: str,
        *,
        json: object = None,
        headers: dict[str, str] | None = None,
    ) -> httpx2.Response:
        async def _send() -> httpx2.Response:
            transport = httpx2.ASGITransport(
                app=self._app,
                raise_app_exceptions=False,
            )
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                return await client.post(path, json=json, headers=headers)

        return asyncio.run(_send())


@contextmanager
def _http(
    override_dependency: Callable[[Callable, object], None],
    service: object,
    user: Any | None = None,
    *,
    override_auth: bool = True,
    patch_disconnect: bool = True,
) -> Iterator[_AppClient]:
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.movies.dependencies import get_movie_service

    account = user or _user()

    async def _session() -> Any:
        yield None

    async def _account() -> Any:
        return account

    async def _connected(_self: Request) -> bool:
        return False

    override_dependency(get_session, _session)
    override_dependency(get_movie_service, lambda: service)
    if override_auth:
        override_dependency(current_active_user, _account)
        override_dependency(current_superuser, _account)
    original_disconnect = Request.is_disconnected
    if patch_disconnect:
        # A connected client must not wait on the test transport's response event.
        Request.is_disconnected = _connected  # type: ignore[method-assign]
    client = _AppClient(app)
    try:
        yield client
    finally:
        if patch_disconnect:
            Request.is_disconnected = original_disconnect  # type: ignore[method-assign]


def _keys(value: object):
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def _crossing_title() -> str:
    core = "Some Movie 2024 1080p BluRay x264-GRP "
    marker = "passkey="
    rest = DISPLAY_NAME_LIMIT - len(core) - len(marker) - len(_FRAGMENT)
    title = core + ("N" * rest) + marker + _FRAGMENT + "AFTERCUT"
    assert _FRAGMENT in title[:DISPLAY_NAME_LIMIT]
    assert len(title) > DISPLAY_NAME_LIMIT
    return title


def test_route_is_session_scoped() -> None:
    from miramedia.torrents.router import explain_acquisition

    assert explain_acquisition.token_scope == TOKEN_SCOPE_SESSION


def test_observer_is_forwarded_on_both_movie_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    service, _movies, indexers = _service(movie, [_result("Some Movie")])
    indexers.allow_search = True
    captured: list[dict[str, object]] = []

    def _evaluate(**kwargs: object) -> list[IndexerQueryResult]:
        captured.append(kwargs)
        return []

    _install_release(monkeypatch)
    monkeypatch.setattr(
        "miramedia.movies.service.evaluate_indexer_query_results",
        _evaluate,
    )
    observer = ScoringDecisionObserver()

    asyncio.run(
        service.get_all_available_torrents_for_movie(
            movie,
            "custom",
            observer=observer,
        )
    )
    plain = asyncio.run(
        service.get_all_available_torrents_for_movie(
            movie,
            observer=observer,
        )
    )

    assert plain == []
    assert indexers.search_calls == 1
    assert indexers.movie_calls == 1
    assert captured[0]["observer"] is observer
    assert captured[0]["query_override"] == "custom"
    assert captured[1]["observer"] is observer
    assert captured[1].get("query_override") is None


def test_service_parity_with_and_without_observer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    rows = [
        _result("Some Movie 2024 1080p BluRay x264-GRP A"),
        _result("Some Movie 2024 720p WEBRip x264-GRP B"),
        _result("Unrelated noise"),
    ]
    _install_config(monkeypatch)
    _install_release(monkeypatch)
    left, _movies, _indexers = _service(movie, copy.deepcopy(rows))
    right, _movies_right, _indexers_right = _service(movie, copy.deepcopy(rows))
    observer = ScoringDecisionObserver()

    with_observer = asyncio.run(
        left.get_all_available_torrents_for_movie(movie, observer=observer)
    )
    without = asyncio.run(right.get_all_available_torrents_for_movie(movie))

    assert [(item.id, item.title, item.score) for item in with_observer] == [
        (item.id, item.title, item.score) for item in without
    ]
    assert with_observer


def test_service_reports_only_the_bounded_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    rows = [
        _result(
            f"Some Movie 2024 1080p BluRay x264-GRP {index}",
            download_url=f"magnet:?xt=urn:btih:{index + 1:040x}",
        )
        for index in range(51)
    ]
    _install_config(monkeypatch)
    _install_release(monkeypatch)
    service, _movies, _indexers = _service(movie, rows)
    observer = ScoringDecisionObserver()

    returned = asyncio.run(
        service.get_all_available_torrents_for_movie(movie, observer=observer)
    )
    report = observer.report()

    assert len(returned) == 51
    assert report.raw_count == 51
    assert report.explained_count == 50
    assert report.omitted_count == 1


def test_supervise_returns_a_finished_result() -> None:
    async def _run() -> None:
        async def _work() -> str:
            return "done"

        async def _connected() -> bool:
            return False

        assert (
            await supervise_explanation(
                _work(),
                is_disconnected=_connected,
                deadline_seconds=5,
            )
            == "done"
        )

    asyncio.run(_run())


def test_supervise_cancels_on_disconnect_and_deadline() -> None:
    async def _run() -> None:
        async def _blocked(flag: asyncio.Event) -> None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                flag.set()
                raise

        disconnected = asyncio.Event()

        async def _disconnect() -> bool:
            return True

        with pytest.raises(ExplanationDisconnectedError):
            await supervise_explanation(
                _blocked(disconnected),
                is_disconnected=_disconnect,
                deadline_seconds=30,
            )
        assert disconnected.is_set()

        timed_out = asyncio.Event()

        async def _connected() -> bool:
            return False

        with pytest.raises(ExplanationTimeoutError):
            await supervise_explanation(
                _blocked(timed_out),
                is_disconnected=_connected,
                deadline_seconds=0,
            )
        assert timed_out.is_set()

        cancelled = asyncio.Event()
        started = asyncio.Event()

        async def _cancel_work() -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        async def _never() -> bool:
            await asyncio.Event().wait()
            return False

        task = asyncio.create_task(
            supervise_explanation(
                _cancel_work(),
                is_disconnected=_never,
                deadline_seconds=30,
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()

    asyncio.run(_run())


def test_second_request_does_not_search_and_later_request_can(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    user = _user()
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = {"n": 0, "inflight": 0}

    async def _lookup(_movie_id: object) -> Movie:
        return movie

    async def _search(*_args: object, **_kwargs: object) -> list[IndexerQueryResult]:
        calls["n"] += 1
        calls["inflight"] += 1
        if calls["inflight"] > 1:
            msg = "second search"
            raise AssertionError(msg)
        entered.set()
        try:
            await release.wait()
        finally:
            calls["inflight"] -= 1
        return []

    service = MagicMock()
    service.get_movie_by_id = _lookup
    service.get_all_available_torrents_for_movie = _search

    async def _run() -> None:
        from miramedia.main import app

        transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            first = asyncio.create_task(client.post(PATH, json=_body(movie.id)))
            await asyncio.wait_for(entered.wait(), timeout=30)
            try:
                second = await client.post(PATH, json=_body(movie.id))
                assert second.status_code == 429
                assert second.json()["detail"] == "explanation_in_progress"
                assert calls["n"] == 1
            finally:
                release.set()
            first_response = await first
            assert first_response.status_code == 200
            assert first_response.json()["raw_count"] == 0
            third = await client.post(PATH, json=_body(movie.id))
            assert third.status_code == 200
            assert calls["n"] == 2

    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.movies.dependencies import get_movie_service

    async def _session() -> Any:
        yield None

    async def _account() -> Any:
        return user

    async def _connected(_self: Request) -> bool:
        return False

    # The test transport's next receive waits until the response finishes.
    # A connected client must not block the handler on that wait.
    monkeypatch.setattr(Request, "is_disconnected", _connected)
    override_dependency(get_session, _session)
    override_dependency(get_movie_service, lambda: service)
    override_dependency(current_active_user, _account)
    override_dependency(current_superuser, _account)
    asyncio.run(_run())


def test_independent_users_can_search_together(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    release = asyncio.Event()
    entered = asyncio.Event()
    calls = {"n": 0}

    async def _lookup(_movie_id: object) -> Movie:
        return movie

    async def _search(*_args: object, **_kwargs: object) -> list[IndexerQueryResult]:
        calls["n"] += 1
        if calls["n"] >= 2:
            entered.set()
        await release.wait()
        return []

    service = MagicMock()
    service.get_movie_by_id = _lookup
    service.get_all_available_torrents_for_movie = _search

    async def _account(request: Request) -> Any:
        return _user(uuid.UUID(request.headers["x-user-id"]))

    async def _run() -> None:
        from miramedia.main import app

        left = uuid.uuid4()
        right = uuid.uuid4()
        transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            first = asyncio.create_task(
                client.post(
                    PATH,
                    json=_body(movie.id),
                    headers={"x-user-id": str(left)},
                )
            )
            second = asyncio.create_task(
                client.post(
                    PATH,
                    json=_body(movie.id),
                    headers={"x-user-id": str(right)},
                )
            )
            try:
                await asyncio.wait_for(entered.wait(), timeout=30)
                assert calls["n"] == 2
            finally:
                release.set()
            responses = await asyncio.gather(first, second)
            assert [item.status_code for item in responses] == [200, 200]

    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.movies.dependencies import get_movie_service

    async def _session() -> Any:
        yield None

    async def _connected(_self: Request) -> bool:
        return False

    monkeypatch.setattr(Request, "is_disconnected", _connected)
    override_dependency(get_session, _session)
    override_dependency(get_movie_service, lambda: service)
    override_dependency(current_active_user, _account)
    override_dependency(current_superuser, _account)
    asyncio.run(_run())


def test_empty_rejected_truncated_and_tied_reports(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    _install_config(monkeypatch)
    _install_release(monkeypatch)
    user = _user()

    empty, _movies, empty_indexers = _service(movie, [])
    with _http(override_dependency, empty, user) as client:
        response = client.post(PATH, json=_body(movie.id))
    assert response.status_code == 200
    body = response.json()
    assert body["raw_count"] == 0
    assert body["retrieval_cache_written"] is False
    assert body["candidates"] == []
    assert body["counts_exclude_pre_evaluator_filters"] is True
    assert empty_indexers.movie_calls == 1
    assert empty_indexers.search_calls == 0

    rejected, _movies, _indexers = _service(movie, [_result("Totally unrelated")])
    with _http(override_dependency, rejected, user) as client:
        response = client.post(PATH, json=_body(movie.id))
    assert response.status_code == 200
    row = response.json()["candidates"][0]
    assert row["outcome"] == "rejected"
    assert row["rejection_stage"] == "relevance"
    assert isinstance(row["final_score"], int)
    assert row["rank"] is None
    assert "download_url" not in row

    tied_rows = [
        _result("Some Movie 2024 1080p BluRay x264-GRP"),
        _result("Some Movie 2024 1080p BluRay x264-GRP"),
    ]
    tied, _movies, _indexers = _service(movie, tied_rows)
    with _http(override_dependency, tied, user) as client:
        response = client.post(PATH, json=_body(movie.id))
    assert response.status_code == 200
    candidates = response.json()["candidates"]
    assert [item["outcome"] for item in candidates] == ["accepted", "accepted"]
    assert [item["tied_with_count"] for item in candidates] == [1, 1]
    assert [item["rank"] for item in candidates] == [1, 2]
    assert response.json()["retrieval_cache_written"] is True

    truncated, _movies, _indexers = _service(
        movie,
        [_result("Some Movie 2024 1080p BluRay x264-GRP")],
    )
    with _http(override_dependency, truncated, user) as client:
        response = client.post(PATH, json=_body(movie.id, max_events=1))
    assert response.status_code == 200
    body = response.json()
    assert body["trace_truncated"] is True
    assert body["candidates"][0]["trace_truncated"] is True
    assert body["candidates"][0]["outcome"] == "accepted"
    assert len(body["candidates"][0]["events"]) == 1


def test_http_report_caps_and_redacts_secrets_past_the_cutoff(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.indexers.config import ScoringRuleSet, TitleScoringRule

    movie = make_movie(name="Some Movie", year=2024)
    ruleset_name = ("R" * 180) + f" token={_FRAGMENT}AFTERCUT"
    _install_config(
        monkeypatch,
        title_scoring_rules=[
            TitleScoringRule(
                name=f"apikey={_FRAGMENT}",
                keywords=["zzmissing"],
                score_modifier=1,
            )
        ],
        scoring_rule_sets=[
            ScoringRuleSet(
                name=ruleset_name,
                libraries=["ALL_MOVIES"],
                rule_names=[f"apikey={_FRAGMENT}"],
            )
        ],
    )
    _install_release(monkeypatch)
    source = _result(
        _crossing_title(),
        indexer=f"https://user:{_FRAGMENT}@indexer.example/get",
        download_url=f"magnet:?xt=urn:btih:{'cd' * 20}&passkey={_FRAGMENT}",
    )
    many = [
        _result(f"Some Movie 2024 1080p BluRay x264-GRP {index}") for index in range(51)
    ]
    capped, _movies, _indexers = _service(movie, many)
    secret, _movies, _indexers = _service(movie, [source])
    user = _user()

    with _http(override_dependency, capped, user) as client:
        capped_response = client.post(PATH, json=_body(movie.id))
    assert capped_response.status_code == 200
    capped_body = capped_response.json()
    assert capped_body["raw_count"] == 51
    assert capped_body["explained_count"] == 50
    assert capped_body["omitted_count"] == 1

    with _http(override_dependency, secret, user) as client:
        response = client.post(PATH, json=_body(movie.id))
    assert response.status_code == 200
    assert _FRAGMENT not in response.text
    assert "AFTERCUT" not in response.text
    assert str(source.id) not in response.text
    assert "magnet:?" not in response.text
    assert "download_url" not in set(_keys(response.json()))
    assert response.json()["retrieval_cache_written"] is True


@pytest.mark.parametrize(
    "name",
    ["torrent_pass", "authkey", "rsskey", "key", "auth", "secret", "Password"],
)
def test_http_report_redacts_credential_parameters(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    _install_config(monkeypatch)
    _install_release(monkeypatch)
    source = _result(f"Some Movie 2024 1080p {name}={_FRAGMENT}&x=1")
    service, _movies, _indexers = _service(movie, [source])

    with _http(override_dependency, service, _user()) as client:
        response = client.post(PATH, json=_body(movie.id))

    assert response.status_code == 200
    title = response.json()["candidates"][0]["title"]
    assert title == "Some Movie 2024 1080p [redacted]&x=1"
    assert _FRAGMENT not in response.text


def test_rejected_contexts_do_not_search(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    service, movies, indexers = _service(movie, [_result("Some Movie")])
    user = _user()
    bodies: list[dict[str, object]] = [
        _body(movie.id, context=context)
        for context in ("season", "episode", "custom_query", "stream")
    ]
    bodies.extend(
        [
            _body(movie.id, quality=["1080p"]),
            _body(movie.id, download_url="magnet:?xt=urn:btih:abc"),
            _body(movie.id, max_candidates=None),
            _body(movie.id, max_candidates=True),
            _body(movie.id, max_events=False),
            _body(movie.id, max_candidates=0),
            _body(movie.id, max_events=201),
        ]
    )
    with _http(override_dependency, service, user) as client:
        for body in bodies:
            response = client.post(PATH, json=body)
            assert response.status_code == 422, body
    assert movies.lookups == 0
    assert indexers.movie_calls == 0
    assert indexers.search_calls == 0


def test_unknown_movie_is_404_and_releases_the_slot(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    _install_release(monkeypatch)
    _install_config(monkeypatch)
    service, _movies, indexers = _service(movie, [])
    user = _user()
    with _http(override_dependency, service, user) as client:
        missing = client.post(PATH, json=_body(uuid.uuid4()))
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Movie not found."
        assert indexers.movie_calls == 0
        follow = client.post(PATH, json=_body(movie.id))
        assert follow.status_code == 200


def test_anonymous_non_superuser_and_api_token_do_not_search(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.auth.api_tokens import generate_token
    from miramedia.auth.token_scopes import (
        SCOPE_DOWNLOADS_WRITE,
        attach_api_token_state,
        enforce_api_token_scopes,
        get_current_request,
    )

    movie = make_movie(name="Some Movie", year=2024)
    service, _movies, indexers = _service(movie, [])

    with _http(override_dependency, service, override_auth=False) as client:
        anonymous = client.post(PATH, json=_body(movie.id))
    assert anonymous.status_code == 401
    assert indexers.movie_calls == 0

    plain = _user()
    plain.is_superuser = False
    plain.movie_libraries = None
    plain.show_libraries = None

    async def _read_session(_self: object, token: str, _manager: object) -> Any:
        if token == "session-user":
            return plain
        return None

    monkeypatch.setattr(
        "miramedia.auth.users.CachedJWTStrategy.read_token",
        _read_session,
    )
    with _http(override_dependency, service, override_auth=False) as client:
        denied = client.post(
            PATH,
            json=_body(movie.id),
            headers={"Authorization": "Bearer session-user"},
        )
    assert denied.status_code == 403
    assert indexers.movie_calls == 0

    token_user = _user()
    plaintext, _, _ = generate_token()

    async def _read_token(_self: object, _token: str, _manager: object) -> Any:
        request = get_current_request()
        if request is not None:
            attach_api_token_state(
                request,
                token_id=uuid.uuid4(),
                scopes=[SCOPE_DOWNLOADS_WRITE],
                preview="abcd",
            )
            await enforce_api_token_scopes(request)
        return token_user

    monkeypatch.setattr(
        "miramedia.auth.api_tokens.DatabaseTokenStrategy.read_token",
        _read_token,
    )
    with _http(override_dependency, service, override_auth=False) as client:
        token = client.post(
            PATH,
            json=_body(movie.id),
            headers={"Authorization": f"Bearer {plaintext}"},
        )
    assert token.status_code == 403
    assert token.json()["detail"] == "This route does not accept API tokens"
    assert indexers.movie_calls == 0


def test_timeout_disconnect_and_failure_release_the_slot(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    movie = make_movie(name="Some Movie", year=2024)
    user = _user()
    mode = {"block": True, "fail": False, "disconnect": False}
    cancelled = asyncio.Event()

    async def _lookup(_movie_id: object) -> Movie:
        return movie

    async def _search(*_args: object, **_kwargs: object) -> list[IndexerQueryResult]:
        if mode["fail"]:
            msg = f"https://evil.example/passkey={_FRAGMENT}"
            raise RuntimeError(msg)
        if not mode["block"]:
            return []
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return []

    service = MagicMock()
    service.get_movie_by_id = _lookup
    service.get_all_available_torrents_for_movie = _search

    async def _disconnected(_self: Request) -> bool:
        return bool(mode["disconnect"])

    monkeypatch.setattr(Request, "is_disconnected", _disconnected)
    monkeypatch.setattr(
        "miramedia.indexers.explanation.EXPLANATION_DEADLINE_SECONDS",
        0,
    )
    with _http(
        override_dependency,
        service,
        user,
        patch_disconnect=False,
    ) as client:
        timed_out = client.post(PATH, json=_body(movie.id))
        assert timed_out.status_code == 504
        assert timed_out.json()["detail"] == "explanation_timeout"
        assert "candidates" not in timed_out.text
        assert cancelled.is_set()

        mode["block"] = False
        monkeypatch.setattr(
            "miramedia.indexers.explanation.EXPLANATION_DEADLINE_SECONDS",
            180.0,
        )
        follow = client.post(PATH, json=_body(movie.id))
        assert follow.status_code == 200

        mode["block"] = True
        mode["disconnect"] = True
        cancelled.clear()
        disconnected = client.post(PATH, json=_body(movie.id))
        assert disconnected.status_code == 499
        assert "evaluator_only" not in disconnected.text
        assert cancelled.is_set()

        mode["disconnect"] = False
        mode["block"] = False
        retried = client.post(PATH, json=_body(movie.id))
        assert retried.status_code == 200

        mode["fail"] = True
        caplog.set_level(logging.ERROR, logger="miramedia.torrents.router")
        failed = client.post(PATH, json=_body(movie.id))
        assert failed.status_code == 500
        assert failed.json()["detail"] == "explanation_failed"
        assert _FRAGMENT not in failed.text
        assert _FRAGMENT not in caplog.text
        assert "RuntimeError" in caplog.text

        mode["fail"] = False
        recovered = client.post(PATH, json=_body(movie.id))
        assert recovered.status_code == 200

    assert try_acquire_explanation_slot(user.id) is True


class _ShowRepo:
    def __init__(self) -> None:
        self.db = object()
        self.show = object()

    async def get_show_by_id(self, show_id: object) -> object:  # noqa: ARG002
        return self.show


class _ShowIndexers:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def search(self, **_kwargs: object) -> list[IndexerQueryResult]:
        self.calls.append("search")
        return []

    async def search_season(self, **_kwargs: object) -> list[IndexerQueryResult]:
        self.calls.append("season")
        return []

    async def search_episode(self, **_kwargs: object) -> list[IndexerQueryResult]:
        self.calls.append("episode")
        return []


def _returns(value: object) -> Callable[..., Coroutine[Any, Any, object]]:
    async def _call(*_args: object, **_kwargs: object) -> object:
        return value

    return _call


def _show_service() -> tuple[Any, _ShowIndexers]:
    from miramedia.shows.service import ShowService

    indexers = _ShowIndexers()
    service = ShowService(
        _ShowRepo(),  # type: ignore[arg-type]
        _NoMutation(),  # type: ignore[arg-type]
        indexers,  # type: ignore[arg-type]
        _NoMutation(),  # type: ignore[arg-type]
    )
    service._get_effective_preferences = lambda _show: (None, None)  # type: ignore[method-assign]
    return service, indexers


def test_show_observer_is_forwarded_on_plain_season_and_episode_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, indexers = _show_service()
    captured: list[dict[str, object]] = []

    def _evaluate(**kwargs: object) -> list[IndexerQueryResult]:
        captured.append(kwargs)
        return []

    _install_release(monkeypatch)
    monkeypatch.setattr(
        "miramedia.shows.service.evaluate_indexer_query_results", _evaluate
    )
    observer = ScoringDecisionObserver()
    show_id = uuid.uuid4()

    asyncio.run(
        service.get_all_available_torrents_for_a_season(1, show_id, observer=observer)
    )
    asyncio.run(
        service.get_all_available_torrents_for_an_episode(
            1, 2, show_id, observer=observer
        )
    )

    assert indexers.calls == ["season", "episode"]
    assert [call["observer"] for call in captured] == [observer, observer]


def test_show_observer_is_forwarded_for_a_custom_query_and_a_special(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, indexers = _show_service()
    captured: list[dict[str, object]] = []

    def _evaluate(**kwargs: object) -> list[IndexerQueryResult]:
        captured.append(kwargs)
        return []

    _install_release(monkeypatch)
    monkeypatch.setattr(
        "miramedia.shows.service.evaluate_indexer_query_results", _evaluate
    )
    show = SimpleNamespace(name="Some Show", seasons=[])
    monkeypatch.setattr(service.show_repository, "get_show_by_id", _returns(show))
    observer = ScoringDecisionObserver()
    show_id = uuid.uuid4()

    async def _run_all() -> None:
        await service.get_all_available_torrents_for_a_season(
            1, show_id, "custom", observer=observer
        )
        await service.get_all_available_torrents_for_an_episode(
            1, 2, show_id, "custom", observer=observer
        )
        await service.get_all_available_torrents_for_an_episode(
            0, 2, show_id, observer=observer
        )

    asyncio.run(_run_all())
    assert indexers.calls == ["search", "search", "search"]
    assert [call["observer"] for call in captured] == [observer] * 3
    assert [call.get("query_override") for call in captured] == [
        "custom",
        "custom",
        None,
    ]


def test_one_stored_release_is_explained_without_a_search(
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.indexers.dependencies import get_indexer_service

    movie = make_movie(name="Some Movie", year=2024)
    _install_config(monkeypatch)
    service, _movies, indexers = _service(movie, [])
    release = _result("Some Movie 2024 1080p BluRay x264-GRP")
    release.score = 5000

    class _Stored:
        async def get_result(self, result_id: object) -> IndexerQueryResult:
            if result_id != release.id:
                message = "This search result is not stored any more. Search again."
                raise NotFoundError(message)
            return release

    override_dependency(get_indexer_service, _Stored)
    with _http(override_dependency, service) as client:
        found = client.post(
            PATH, json=_body(movie.id, indexer_result_id=str(release.id))
        )
        gone = client.post(
            PATH, json=_body(movie.id, indexer_result_id=str(uuid.uuid4()))
        )

    assert found.status_code == 200
    body = found.json()
    assert body["retrieval_cache_written"] is False
    (candidate,) = body["candidates"]
    assert candidate["outcome"] == "accepted"
    # The score of the first search is not added a second time.
    assert candidate["final_score"] < 5000
    assert release.score == 5000
    assert gone.status_code == 404
    assert "Search again" in gone.json()["detail"]
    assert indexers.movie_calls == 0
    assert indexers.search_calls == 0


class _FakeShows:
    def __init__(self, show_id: uuid.UUID) -> None:
        self.show_id = show_id
        self.calls: list[tuple[str, tuple[object, ...], object]] = []

    async def get_show_by_id(self, show_id: object) -> object:
        if show_id != self.show_id:
            raise NotFoundError
        return object()

    async def get_all_available_torrents_for_a_season(
        self, *args: object, observer: object
    ) -> list[IndexerQueryResult]:
        self.calls.append(("season", args, observer))
        return []

    async def get_all_available_torrents_for_an_episode(
        self, *args: object, observer: object
    ) -> list[IndexerQueryResult]:
        self.calls.append(("episode", args, observer))
        return []


def test_show_route_runs_the_season_or_episode_search(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.shows.dependencies import get_show_service

    show_id = uuid.uuid4()
    shows = _FakeShows(show_id)
    movie = make_movie(name="Some Movie", year=2024)
    service, movies, _indexers = _service(movie, [])
    override_dependency(get_show_service, lambda: shows)
    with _http(override_dependency, service) as client:
        season = client.post(PATH, json=_body(show_id, context="show", season_number=2))
        episode = client.post(
            PATH,
            json=_body(show_id, context="show", season_number=2, episode_number=3),
        )
        missing = client.post(
            PATH, json=_body(uuid.uuid4(), context="show", season_number=1)
        )

    assert season.status_code == 200
    assert season.json()["context"] == "show"
    assert episode.status_code == 200
    assert [(kind, args) for kind, args, _ in shows.calls] == [
        ("season", (2, show_id, None)),
        ("episode", (2, 3, show_id, None)),
    ]
    assert all(isinstance(obs, ScoringDecisionObserver) for _, _, obs in shows.calls)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Show not found."
    assert movies.lookups == 0
