"""Minimal synchronous TVDB v4 API client.

Covers only the endpoints MiraMedia uses. Every method returns the ``data``
field of the TVDB JSON envelope.
"""

import logging
import threading
from functools import lru_cache
from typing import Any

import httpx2

log = logging.getLogger(__name__)

TVDB_BASE_URL = "https://api4.thetvdb.com/v4"


class TvdbError(ValueError):
    """Raised when TVDB rejects a login or a request."""


class TvdbUnreachableError(TvdbError, ConnectionError):
    """TVDB did not answer. Callers can try another provider or try later."""


class TvdbClient:
    """TVDB v4 client. It logs in for the first request and keeps the token.

    One client can serve many threads.
    """

    def __init__(
        self,
        api_key: str,
        pin: str = "",
        *,
        base_url: str = TVDB_BASE_URL,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = httpx2.Client(
            timeout=httpx2.Timeout(30.0, connect=10.0),
            transport=transport,
        )
        self._credentials = {"apikey": api_key} | ({"pin": pin} if pin else {})
        self._token = ""
        self._login_lock = threading.Lock()

    def close(self) -> None:
        self._http.close()

    def _authorization(self, rejected: str = "") -> str:
        """The bearer token. ``rejected`` is a token that TVDB refused."""
        with self._login_lock:
            if self._token == rejected:
                self._token = self._login()
            return self._token

    def _login(self) -> str:
        try:
            response = self._http.post(
                f"{self._base_url}/login", json=self._credentials
            )
        except httpx2.HTTPError as exc:
            msg = f"TVDB login failed: {type(exc).__name__}"
            raise TvdbUnreachableError(msg) from exc
        payload = _json_or_empty(response)
        if response.is_error:
            msg = (
                f"TVDB login failed: HTTP {response.status_code}, "
                f"{payload.get('message') or 'UNKNOWN FAILURE'}"
            )
            raise (TvdbUnreachableError if response.is_server_error else TvdbError)(msg)
        try:
            return payload["data"]["token"]
        except (KeyError, TypeError) as exc:
            msg = "TVDB login response did not contain a token"
            raise TvdbError(msg) from exc

    def _get(self, path: str, **params: str | int | None) -> Any:  # noqa: ANN401 - JSON `data` is dict or list
        query = {k: v for k, v in params.items() if v is not None}
        url = f"{self._base_url}/{path}"
        token = self._authorization()
        try:
            response = self._authorized_get(url, query, token)
            if response.status_code == 401:
                # A token expires after one month.
                token = self._authorization(rejected=token)
                response = self._authorized_get(url, query, token)
        except httpx2.HTTPError as exc:
            msg = f"failed to get {url}\n  {type(exc).__name__}"
            raise TvdbUnreachableError(msg) from exc
        payload = _json_or_empty(response)
        data = payload.get("data")
        if (
            not response.is_error
            and data is not None
            and payload.get("status", "failure") != "failure"
        ):
            return data
        msg = f"failed to get {url}\n  {payload.get('message') or 'UNKNOWN FAILURE'}"
        raise (TvdbUnreachableError if response.is_server_error else TvdbError)(msg)

    def _authorized_get(
        self, url: str, query: dict[str, str | int], token: str
    ) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {token}"}
        return self._http.get(url, params=query, headers=headers)

    def get_series_extended(self, series_id: int, *, short: bool = False) -> dict:
        return self._get(
            f"series/{series_id}/extended", short="true" if short else None
        )

    def get_season_extended(self, season_id: int) -> dict:
        return self._get(f"seasons/{season_id}/extended")

    def get_movie_extended(self, movie_id: int, *, short: bool = False) -> dict:
        return self._get(
            f"movies/{movie_id}/extended",
            meta="translations",
            short="true" if short else None,
        )

    def search(self, query: str, *, type: str | None = None) -> list[dict]:  # noqa: A002 - TVDB's parameter name
        return self._get("search", query=query, type=type)


@lru_cache(maxsize=2)
def shared_tvdb_client(api_key: str) -> TvdbClient:
    """One client for each API key, so that providers share one login."""
    return TvdbClient(api_key)


def _json_or_empty(response: httpx2.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}
