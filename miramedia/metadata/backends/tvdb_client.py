"""Minimal synchronous TVDB v4 API client.

Covers only the endpoints MiraMedia uses. Every method returns the ``data``
field of the TVDB JSON envelope.
"""

import logging
from typing import Any

import httpx2

log = logging.getLogger(__name__)

TVDB_BASE_URL = "https://api4.thetvdb.com/v4"


class TvdbError(Exception):
    """Raised when TVDB rejects a login or a request."""


class TvdbClient:
    """TVDB v4 client. Logs in on construction and sends the bearer token."""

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
        try:
            self._http.headers["Authorization"] = f"Bearer {self._login(api_key, pin)}"
        except BaseException:
            self._http.close()
            raise

    def close(self) -> None:
        self._http.close()

    def _login(self, api_key: str, pin: str) -> str:
        body = {"apikey": api_key}
        if pin:
            body["pin"] = pin
        try:
            response = self._http.post(f"{self._base_url}/login", json=body)
        except httpx2.HTTPError as exc:
            msg = f"TVDB login failed: {type(exc).__name__}"
            raise TvdbError(msg) from exc
        payload = _json_or_empty(response)
        if response.is_error:
            msg = (
                f"TVDB login failed: HTTP {response.status_code}, "
                f"{payload.get('message') or 'UNKNOWN FAILURE'}"
            )
            raise TvdbError(msg)
        try:
            return payload["data"]["token"]
        except (KeyError, TypeError) as exc:
            msg = "TVDB login response did not contain a token"
            raise TvdbError(msg) from exc

    def _get(self, path: str, **params: str | int | None) -> Any:  # noqa: ANN401 - JSON `data` is dict or list
        query = {k: v for k, v in params.items() if v is not None}
        url = f"{self._base_url}/{path}"
        try:
            response = self._http.get(url, params=query)
        except httpx2.HTTPError as exc:
            msg = f"failed to get {url}\n  {type(exc).__name__}"
            raise ValueError(msg) from exc
        payload = _json_or_empty(response)
        data = payload.get("data")
        if (
            not response.is_error
            and data is not None
            and payload.get("status", "failure") != "failure"
        ):
            return data
        msg = f"failed to get {url}\n  {payload.get('message') or 'UNKNOWN FAILURE'}"
        raise ValueError(msg)

    def get_series_extended(self, series_id: int, *, short: bool = False) -> dict:
        return self._get(
            f"series/{series_id}/extended", short="true" if short else None
        )

    def get_season_extended(self, season_id: int) -> dict:
        return self._get(f"seasons/{season_id}/extended")

    def get_movie_extended(self, movie_id: int, *, short: bool = False) -> dict:
        return self._get(f"movies/{movie_id}/extended", short="true" if short else None)

    def get_all_series(self, page: int | None = None) -> list[dict]:
        return self._get("series", page=page)

    def get_all_movies(self, page: int | None = None) -> list[dict]:
        return self._get("movies", page=page)

    def search(self, query: str, *, type: str | None = None) -> list[dict]:  # noqa: A002 - TVDB's parameter name
        return self._get("search", query=query, type=type)


def _json_or_empty(response: httpx2.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}
