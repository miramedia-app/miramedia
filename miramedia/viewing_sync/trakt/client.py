"""HTTP client for Trakt: the connection of an account and its plays.

The device flow of Trakt needs no client secret. An access token works for 7
days. Each refresh token works one time, and the answer has the next one.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Self

import httpx2

from miramedia.version import APP_VERSION
from miramedia.viewing_sync.digest import payload_digest_for_event
from miramedia.viewing_sync.jellyfin.client import parse_remote_at
from miramedia.viewing_sync.schemas import ExternalViewingEvent, MediaKind

CONNECTOR = "trakt"
_AUTH_URL = "https://auth.trakt.tv"
_API_URL = "https://api.trakt.tv"
_TIMEOUT = 30
_PAGE_SIZE = 250
# Trakt accepts 500 requests in 5 minutes, so a longer history needs more runs.
_MAX_PAGES = 200
_MAX_WAIT_SECONDS = 30


class TraktError(RuntimeError):
    pass


class TraktAccountLostError(TraktError):
    """Trakt does not accept the connection of this user any more."""


class TraktCodeRejectedError(TraktError):
    """The user refused the code, or the code is too old."""


@dataclass(frozen=True, slots=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_url: str
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class TraktTokens:
    access_token: str
    refresh_token: str
    expires_at: datetime


class TraktClient:
    def __init__(self, client_id: str, access_token: str = "") -> None:
        self._client_id = client_id
        headers = {
            "Accept": "application/json",
            "User-Agent": f"MiraMedia/{APP_VERSION}",
            "trakt-api-key": client_id,
            "trakt-api-version": "2",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        self._client = httpx2.Client(headers=headers, timeout=_TIMEOUT)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._client.close()

    # ---- connection of an account --------------------------------------

    def start_device(self) -> DeviceCode:
        response = self._auth("/oauth/device/code")
        if response.status_code != 200:
            raise _failure(response)
        body = response.json()
        return DeviceCode(
            device_code=str(body["device_code"]),
            user_code=str(body["user_code"]),
            verification_url=str(body["verification_url"]),
            expires_in=int(body["expires_in"]),
            interval=int(body["interval"]),
        )

    def poll_device(self, device_code: str) -> TraktTokens | None:
        """Return the tokens, or None while the user did not answer."""
        response = self._auth("/oauth/device/token", code=device_code)
        if response.status_code in {400, 429}:
            return None
        if response.status_code in {404, 409, 410, 418}:
            msg = "Trakt did not accept the code. Start again."
            raise TraktCodeRejectedError(msg)
        return _tokens(response)

    def refresh(self, refresh_token: str) -> TraktTokens:
        response = self._auth(
            "/oauth/token", refresh_token=refresh_token, grant_type="refresh_token"
        )
        if response.status_code in {400, 401, 403}:
            msg = "The connection to Trakt ended. Connect the account again."
            raise TraktAccountLostError(msg)
        return _tokens(response)

    def revoke(self, access_token: str) -> None:
        self._auth("/oauth/revoke", token=access_token)

    def _auth(self, path: str, **body: str) -> httpx2.Response:
        try:
            return self._client.post(
                f"{_AUTH_URL}{path}", json={"client_id": self._client_id, **body}
            )
        except httpx2.RequestError as exc:
            raise _unreachable(exc) from None

    # ---- plays ---------------------------------------------------------

    def iter_history(self, since: datetime | None) -> Iterator[dict[str, Any]]:
        """Read the watched titles, newest first."""
        yield from self._pages("/sync/history", since)

    def iter_playback(self, since: datetime | None) -> Iterator[dict[str, Any]]:
        """Read the titles that the user paused, newest first."""
        yield from self._pages("/sync/playback", since)

    def _pages(self, path: str, since: datetime | None) -> Iterator[dict[str, Any]]:
        params: dict[str, str | int] = {"extended": "full", "limit": _PAGE_SIZE}
        if since is not None:
            params["start_at"] = since.astimezone(UTC).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
        for page in range(1, _MAX_PAGES + 1):
            rows = self._get(path, {**params, "page": page})
            # Trakt cannot count all pages. Only an empty page is the end.
            if not rows:
                return
            yield from rows
        msg = "The Trakt history is too long."
        raise TraktError(msg)

    def _get(self, path: str, params: dict[str, str | int]) -> list[dict[str, Any]]:
        for attempt in range(3):
            try:
                response = self._client.get(f"{_API_URL}{path}", params=params)
            except httpx2.RequestError as exc:
                raise _unreachable(exc) from None
            if response.status_code == 429 and attempt < 2:
                time.sleep(_retry_after(response))
                continue
            if response.status_code == 401:
                msg = "The connection to Trakt ended. Connect the account again."
                raise TraktAccountLostError(msg)
            if response.status_code != 200:
                raise _failure(response)
            body = response.json()
            return body if isinstance(body, list) else []
        msg = "Trakt accepts no more requests now."
        raise TraktError(msg)


def _retry_after(response: httpx2.Response) -> float:
    try:
        seconds = float(response.headers.get("Retry-After", 5))
    except ValueError:
        seconds = 5
    return min(max(seconds, 1), _MAX_WAIT_SECONDS)


def _tokens(response: httpx2.Response) -> TraktTokens:
    if response.status_code != 200:
        raise _failure(response)
    body = response.json()
    return TraktTokens(
        access_token=str(body["access_token"]),
        refresh_token=str(body["refresh_token"]),
        expires_at=datetime.now(UTC) + timedelta(seconds=int(body["expires_in"])),
    )


def _failure(response: httpx2.Response) -> TraktError:
    if response.status_code in {401, 403}:
        return TraktError("Trakt refused the client ID.")
    return TraktError(f"Trakt answered HTTP {response.status_code}.")


def _unreachable(exc: Exception) -> TraktError:
    return TraktError(f"Trakt did not answer ({type(exc).__name__}).")


def trakt_item_to_event(
    raw: dict[str, Any], *, connector_user_id: str
) -> ExternalViewingEvent | None:
    """Return the event of a row of the history or of the playback list."""
    kind = raw.get("type")
    title = raw.get("movie") if kind == "movie" else raw.get("episode")
    if kind not in {"movie", "episode"} or not isinstance(title, dict):
        return None
    show = raw.get("show") or {}
    # An episode is found by its show, like in the other connectors.
    ids = (title if kind == "movie" else show).get("ids") or {}
    trakt_id = (title.get("ids") or {}).get("trakt")
    if trakt_id is None:
        return None
    watched_at = raw.get("watched_at")
    duration_ms = int(title.get("runtime") or 0) * 60_000
    # Trakt has a percentage. A title that is complete is in the history.
    share = float(raw.get("progress") or 0) / 100
    event = ExternalViewingEvent(
        connector=CONNECTOR,
        connector_user_id=connector_user_id,
        connector_item_id=f"{kind}:{trakt_id}",
        media_kind=MediaKind(kind),
        provider_ids={
            name: str(ids[name]) for name in ("imdb", "tmdb", "tvdb") if ids.get(name)
        },
        season_number=title.get("season") if kind == "episode" else None,
        episode_number=title.get("number") if kind == "episode" else None,
        episode_number_end=None,
        position_ms=0 if watched_at else int(duration_ms * share),
        duration_ms=duration_ms,
        remote_played=bool(watched_at),
        remote_at=parse_remote_at(watched_at or raw.get("paused_at")),
        payload_digest="",
        title=str(title.get("title") or ""),
        year=title.get("year") if kind == "movie" else show.get("year"),
        series_name=show.get("title"),
        play_count=1 if watched_at else 0,
    )
    return replace(event, payload_digest=payload_digest_for_event(event))


def read_events(
    client: TraktClient, connector_user_id: str, since: datetime | None
) -> list[ExternalViewingEvent]:
    """Return one event for each title. A watched title wins over a paused one."""
    events: dict[str, ExternalViewingEvent] = {}
    for rows in (client.iter_history(since), client.iter_playback(since)):
        for raw in rows:
            event = trakt_item_to_event(raw, connector_user_id=connector_user_id)
            # A user can mark a title as watched without a date.
            if event is not None and event.remote_at is not None:
                events.setdefault(event.connector_item_id, event)
    return list(events.values())
