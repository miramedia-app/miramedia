import json

import httpx2
import pytest

from miramedia.metadata.backends.tvdb_client import TvdbClient, TvdbError

LOGIN_OK = {"status": "success", "data": {"token": "tok-123"}}


def _client(handler, pin: str = "") -> tuple[TvdbClient, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []

    def wrapped(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.url.path == "/v4/login":
            return handler(request) if handler else httpx2.Response(200, json=LOGIN_OK)
        return handler(request)

    client = TvdbClient("key-1", pin, transport=httpx2.MockTransport(wrapped))
    return client, seen


def _ok(data):
    return lambda request: (
        httpx2.Response(200, json=LOGIN_OK)
        if request.url.path == "/v4/login"
        else httpx2.Response(200, json={"status": "success", "data": data})
    )


def test_login_and_bearer_header() -> None:
    client, seen = _client(_ok({"id": 1}), pin="1234")
    assert client.get_season_extended(5) == {"id": 1}
    login, get = seen
    assert login.method == "POST"
    assert str(login.url) == "https://api4.thetvdb.com/v4/login"
    assert json.loads(login.content) == {"apikey": "key-1", "pin": "1234"}
    assert get.headers["Authorization"] == "Bearer tok-123"


def test_login_without_pin_omits_it() -> None:
    _, seen = _client(_ok({}))
    assert json.loads(seen[0].content) == {"apikey": "key-1"}


def test_login_failure_raises_without_leaking_key() -> None:
    def handler(_request):
        return httpx2.Response(401, json={"message": "Invalid API key"})

    with pytest.raises(TvdbError) as exc:
        _client(handler)
    assert "Invalid API key" in str(exc.value)
    assert "key-1" not in str(exc.value)


def test_login_without_token_raises() -> None:
    with pytest.raises(TvdbError):
        _client(lambda _r: httpx2.Response(200, json={"data": {}}))


@pytest.mark.parametrize(
    ("call", "path", "query"),
    [
        (lambda c: c.get_series_extended(7), "/v4/series/7/extended", ""),
        (
            lambda c: c.get_series_extended(7, short=True),
            "/v4/series/7/extended",
            "short=true",
        ),
        (lambda c: c.get_season_extended(9), "/v4/seasons/9/extended", ""),
        (lambda c: c.get_movie_extended(3), "/v4/movies/3/extended", ""),
        (lambda c: c.get_all_series(), "/v4/series", ""),
        (lambda c: c.get_all_movies(page=2), "/v4/movies", "page=2"),
        (lambda c: c.search("the wire"), "/v4/search", "query=the+wire"),
        (
            lambda c: c.search("tt0306414", type="series"),
            "/v4/search",
            "query=tt0306414&type=series",
        ),
    ],
)
def test_method_urls_and_data(call, path, query) -> None:
    client, seen = _client(_ok([{"x": 1}]))
    assert call(client) == [{"x": 1}]
    request = seen[-1]
    assert request.method == "GET"
    assert request.url.path == path
    assert request.url.query.decode() == query


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(500, text="boom"),
        httpx2.Response(404, json={"status": "failure", "message": "Not Found"}),
        httpx2.Response(200, json={"status": "failure", "message": "nope"}),
        httpx2.Response(200, json={"status": "success"}),
        httpx2.Response(200, text="not json"),
    ],
)
def test_failed_requests_raise_value_error(response) -> None:
    def handler(request):
        if request.url.path == "/v4/login":
            return httpx2.Response(200, json=LOGIN_OK)
        return response

    client, _ = _client(handler)
    with pytest.raises(ValueError, match="failed to get"):
        client.get_movie_extended(1)


def test_transport_error_raises_value_error() -> None:
    def handler(request):
        if request.url.path == "/v4/login":
            return httpx2.Response(200, json=LOGIN_OK)
        msg = "down"
        raise httpx2.ConnectError(msg, request=request)

    client, _ = _client(handler)
    with pytest.raises(ValueError, match="failed to get"):
        client.search("x")
