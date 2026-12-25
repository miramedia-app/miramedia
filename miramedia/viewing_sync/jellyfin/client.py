"""HTTP client for the user data of Jellyfin and Emby."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Self, cast
from urllib.parse import quote

import httpx2

from miramedia.notifications.destination_policy import validate_webhook_url
from miramedia.viewing_sync.digest import payload_digest_for_event
from miramedia.viewing_sync.matcher import normalize_provider_ids
from miramedia.viewing_sync.redact import redact_secret_text
from miramedia.viewing_sync.schemas import ExternalViewingEvent, MediaKind

log = logging.getLogger(__name__)

_TICKS_PER_MS = 10_000
_PAGE_SIZE = 100
_CATALOG_PAGE_SIZE = 500
_MAX_ATTEMPTS = 3
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_RETRY_BACKOFF_S = (0.5, 1.0)
_SERIES_PAGE_SIZE = 50
# Progress can arrive with an older date than the newest item of the last read.
_READ_OVERLAP = timedelta(days=1)

_ITEM_FIELDS = (
    "ProviderIds,UserData,ParentIndexNumber,IndexNumber,IndexNumberEnd,"
    "RunTimeTicks,SeriesId,Type,Name,ProductionYear,SeriesName"
)
# Emby leaves these values out when a client does not name them.
_EMBY_USER_FIELDS = ",UserDataLastPlayedDate,UserDataPlayCount"


class JellyfinError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class JellyfinUser:
    id: str
    name: str


class JellyfinClient:
    _api_key: str
    _client: httpx2.Client

    def __init__(
        self,
        *,
        url: str,
        api_key: str,
        timeout_seconds: float = 30,
        allow_private_network: bool = True,
        allow_insecure_transport: bool = True,
        server: Literal["jellyfin", "emby"] = "jellyfin",
    ) -> None:
        base = (url or "").rstrip("/")
        if not base:
            msg = "Jellyfin url is not configured"
            raise JellyfinError(msg)
        if not api_key:
            msg = "Jellyfin api_key is not configured"
            raise JellyfinError(msg)
        decision = validate_webhook_url(
            base,
            allow_private_network=allow_private_network,
            allow_insecure_transport=allow_insecure_transport,
        )
        if not decision.allowed:
            reason = decision.reason.value if decision.reason else "rejected"
            msg = f"Jellyfin url rejected: {reason}"
            raise JellyfinError(msg)
        self._api_key = api_key
        self._emby = server == "emby"
        if self._emby and not base.endswith("/emby"):
            base += "/emby"
        self._fields = _ITEM_FIELDS + (_EMBY_USER_FIELDS if self._emby else "")
        self._client = httpx2.Client(
            base_url=base,
            headers={
                "Accept": "application/json",
                **(
                    {"X-Emby-Token": api_key}
                    if self._emby
                    else {"Authorization": _auth_header(api_key)}
                ),
            },
            timeout=timeout_seconds,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def list_users(self) -> list[JellyfinUser]:
        data = self._request("GET", "/Users/Query" if self._emby else "/Users")
        if isinstance(data, dict):
            data = data.get("Items")
        users: list[JellyfinUser] = []
        for raw in data if isinstance(data, list) else []:
            user_id = raw.get("Id")
            if not user_id:
                continue
            users.append(JellyfinUser(id=str(user_id), name=str(raw.get("Name") or "")))
        return users

    def iter_user_items(
        self,
        user_id: str,
        *,
        min_last_played_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Read the items of a user, the newest played date first.

        With ``min_last_played_date``, the read stops at older items.
        """
        oldest = (
            min_last_played_date.astimezone(UTC) - _READ_OVERLAP
            if min_last_played_date is not None
            else None
        )

        items: list[dict[str, Any]] = []
        # The server has no filter for the played date. Items without a date
        # come last in this order.
        for item in self._iter_items(
            user_id,
            includeItemTypes="Movie,Episode",
            sortBy="DatePlayed",
            sortOrder="Descending",
        ):
            if oldest is not None and _is_before(item, oldest):
                break
            items.append(item)
        return items

    def list_movies(self, user_id: str) -> list[dict[str, Any]]:
        return list(
            self._iter_items(
                user_id, limit=_CATALOG_PAGE_SIZE, includeItemTypes="Movie"
            )
        )

    def list_series(self, user_id: str) -> list[dict[str, Any]]:
        return list(
            self._iter_items(
                user_id, limit=_CATALOG_PAGE_SIZE, includeItemTypes="Series"
            )
        )

    def list_episodes(self, user_id: str, series_id: str) -> list[dict[str, Any]]:
        return list(
            self._iter_items(
                user_id,
                limit=_CATALOG_PAGE_SIZE,
                includeItemTypes="Episode",
                parentId=series_id,
            )
        )

    def set_user_data(self, user_id: str, item_id: str, data: dict[str, Any]) -> None:
        """Change the named values of an item for a user. The others stay."""
        item = quote(item_id, safe="")
        if self._emby:
            path = f"/Users/{quote(user_id, safe='')}/Items/{item}/UserData"
            self._request("POST", path, json=data)
        else:
            self._request(
                "POST",
                f"/UserItems/{item}/UserData",
                params={"userId": user_id},
                json=data,
            )

    def _iter_items(
        self, user_id: str, *, limit: int = _PAGE_SIZE, **filters: str
    ) -> Iterator[dict[str, Any]]:
        start_index = 0
        while True:
            page = self._get_items(
                user_id,
                recursive="true",
                fields=self._fields,
                enableUserData="true",
                limit=limit,
                startIndex=start_index,
                **filters,
            )
            batch = page.get("Items") or []
            yield from batch
            start_index += len(batch)
            if not batch or start_index >= int(page.get("TotalRecordCount") or 0):
                return

    def _get_items(self, user_id: str, **params: str | int) -> dict[str, Any]:
        if self._emby:
            path = f"/Users/{quote(user_id, safe='')}/Items"
            page = self._request("GET", path, params={**params})
        else:
            page = self._request("GET", "/Items", params={"userId": user_id, **params})
        return cast(dict[str, Any], page) if isinstance(page, dict) else {}

    def series_provider_ids(
        self, user_id: str, series_ids: Iterable[str]
    ) -> dict[str, dict[str, str]]:
        """Return the provider IDs of each series, by the ID of the series."""
        wanted = sorted({guid_key(series_id) for series_id in series_ids})
        found: dict[str, dict[str, str]] = {}
        for start in range(0, len(wanted), _SERIES_PAGE_SIZE):
            page = self._get_items(
                user_id,
                ids=",".join(wanted[start : start + _SERIES_PAGE_SIZE]),
                fields="ProviderIds",
                limit=_SERIES_PAGE_SIZE,
            )
            for row in page.get("Items") or []:
                found[guid_key(str(row.get("Id") or ""))] = normalize_provider_ids(
                    row.get("ProviderIds") or {}
                )
        return found

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json: dict[str, Any] | None = None,
    ) -> object:
        last_error: Exception | None = None
        for attempt in range(_MAX_ATTEMPTS):
            try:
                response = self._client.request(method, path, params=params, json=json)
            except httpx2.RequestError as exc:
                last_error = exc
                if attempt + 1 < _MAX_ATTEMPTS:
                    time.sleep(
                        _RETRY_BACKOFF_S[min(attempt, len(_RETRY_BACKOFF_S) - 1)]
                    )
                    continue
                msg = redact_secret_text(str(exc), api_key=self._api_key)
                raise JellyfinError(msg) from exc
            if (
                response.status_code in _RETRYABLE_STATUS
                and attempt + 1 < _MAX_ATTEMPTS
            ):
                time.sleep(_RETRY_BACKOFF_S[min(attempt, len(_RETRY_BACKOFF_S) - 1)])
                continue
            if response.status_code >= 400:
                msg = redact_secret_text(
                    f"HTTP {response.status_code}",
                    api_key=self._api_key,
                )
                raise JellyfinError(msg)
            if not response.content:
                return None
            return response.json()
        if last_error is not None:
            msg = redact_secret_text(str(last_error), api_key=self._api_key)
            raise JellyfinError(msg) from last_error
        msg = "Jellyfin request failed"
        raise JellyfinError(msg)


def guid_key(value: str) -> str:
    """Return one form of a Jellyfin ID. The server sends it without hyphens."""
    return value.replace("-", "").strip().lower()


def _is_before(raw: dict[str, Any], oldest: datetime) -> bool:
    played_at = parse_remote_at((raw.get("UserData") or {}).get("LastPlayedDate"))
    return played_at is None or played_at < oldest


def _auth_header(api_key: str) -> str:
    return (
        'MediaBrowser Client="MiraMedia", Device="MiraMedia", '
        'DeviceId="miramedia-viewing-sync", Version="1.0.0", '
        f'Token="{api_key}"'
    )


def parse_remote_at(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def has_play_signal(raw: dict[str, Any]) -> bool:
    user_data = raw.get("UserData") or {}
    if user_data.get("LastPlayedDate"):
        return True
    if int(user_data.get("PlayCount") or 0) > 0:
        return True
    ticks = int(user_data.get("PlaybackPositionTicks") or 0)
    return ticks > 0


def jellyfin_item_to_event(
    raw: dict[str, Any],
    *,
    connector_user_id: str,
    connector: str = "jellyfin",
    series_ids: dict[str, dict[str, str]] | None = None,
    played_only: bool = True,
) -> ExternalViewingEvent | None:
    """Return the event of an item, or None when the user did not play it.

    ``series_ids`` holds the provider IDs of each series. An episode has its own
    IDs too, but these can be equal to the ID of a different show.
    """
    if played_only and not has_play_signal(raw):
        return None
    user_data = raw.get("UserData") or {}

    item_type = str(raw.get("Type") or "")
    if item_type == "Movie":
        media_kind = MediaKind.movie
    elif item_type == "Episode":
        media_kind = MediaKind.episode
    else:
        return None

    provider_ids = normalize_provider_ids(raw.get("ProviderIds") or {})
    if media_kind == MediaKind.episode:
        series_key = guid_key(str(raw.get("SeriesId") or ""))
        provider_ids = (series_ids or {}).get(series_key, {})

    ticks = int(user_data.get("PlaybackPositionTicks") or 0)
    runtime_ticks = int(raw.get("RunTimeTicks") or 0)
    position_ms = ticks // _TICKS_PER_MS
    duration_ms = runtime_ticks // _TICKS_PER_MS

    event = ExternalViewingEvent(
        connector=connector,
        connector_user_id=connector_user_id,
        connector_item_id=str(raw.get("Id") or ""),
        media_kind=media_kind,
        provider_ids=provider_ids,
        season_number=_optional_int(raw.get("ParentIndexNumber")),
        episode_number=_optional_int(raw.get("IndexNumber")),
        episode_number_end=_optional_int(raw.get("IndexNumberEnd")),
        position_ms=position_ms,
        duration_ms=duration_ms,
        remote_played=bool(user_data.get("Played")),
        remote_at=parse_remote_at(user_data.get("LastPlayedDate")),
        payload_digest="",
        title=str(raw.get("Name") or ""),
        year=_optional_int(raw.get("ProductionYear")),
        series_name=str(raw.get("SeriesName") or "") or None,
        play_count=int(user_data.get("PlayCount") or 0),
    )
    return replace(event, payload_digest=payload_digest_for_event(event))


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None
