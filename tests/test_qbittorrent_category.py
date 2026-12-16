"""DB-free regression: torrent add uses the configured qBittorrent category."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.paths import torrent_title_path_component
from miramedia.torrents.schemas import TorrentStatus

TORRENT_HASH = "a" * 40
MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
TITLE = "Safe.Release.1080p"


class StatefulFakeQbittorrentApi:
    """In-memory qBittorrent API: categories and added torrents."""

    def __init__(self) -> None:
        self.categories: dict[str, dict[str, str]] = {}
        self.added: list[dict[str, str]] = []
        self.logged_in = False
        self.logout_count = 0
        self.create_category_calls: list[tuple[str, str]] = []
        self.edit_category_calls: list[tuple[str, str]] = []

    def auth_log_in(self) -> None:
        self.logged_in = True

    def auth_log_out(self) -> None:
        self.logged_in = False
        self.logout_count += 1

    def torrents_categories(self) -> dict[str, dict[str, str]]:
        return dict(self.categories)

    def torrents_create_category(self, *, name: str, save_path: str) -> None:
        self.create_category_calls.append((name, save_path))
        self.categories[name] = {"savePath": save_path}

    def torrents_edit_category(self, *, name: str, save_path: str) -> None:
        self.edit_category_calls.append((name, save_path))
        self.categories[name] = {"savePath": save_path}

    def torrents_info(self, *, torrent_hashes: str) -> list[dict[str, object]]:
        for entry in self.added:
            if entry.get("hash") == torrent_hashes:
                return [
                    {
                        "state": "unknown",
                        "progress": 0.0,
                        "num_leechs": 0,
                        "num_seeds": 0,
                        "dlspeed": 0,
                    }
                ]
        return []

    def torrents_add(
        self, *, category: str, urls: str, save_path: str, answer: str = "Ok."
    ) -> str:
        self.added.append(
            {
                "category": category,
                "urls": urls,
                "save_path": save_path,
                "hash": TORRENT_HASH,
            }
        )
        return answer


def _qb_config(
    *,
    category_name: str = "MiraMedia",
    category_save_path: str = "/data/torrents/miramedia",
) -> SimpleNamespace:
    return SimpleNamespace(
        host="localhost",
        port=8080,
        username="admin",
        password="admin",
        category_name=category_name,
        category_save_path=category_save_path,
    )


def _indexer() -> IndexerQueryResult:
    return IndexerQueryResult(
        title=TITLE,
        download_url=MAGNET,
        flags=[],
        size=1,
        usenet=False,
        age=0,
        indexer="test",
    )


def _make_client(
    api: StatefulFakeQbittorrentApi,
    *,
    category_name: str = "MiraMedia",
    category_save_path: str = "/data/torrents/miramedia",
) -> QbittorrentDownloadClient:
    client = object.__new__(QbittorrentDownloadClient)
    client.api_client = api
    client.config = _qb_config(
        category_name=category_name,
        category_save_path=category_save_path,
    )
    return client


def _patch_hash() -> object:
    return patch(
        "miramedia.torrents.backends.qbittorrent.get_torrent_hash",
        return_value=TORRENT_HASH,
    )


def test_download_uses_default_configured_category() -> None:
    api = StatefulFakeQbittorrentApi()
    api.categories["MiraMedia"] = {"savePath": "/data/torrents/miramedia"}
    client = _make_client(api)

    with _patch_hash():
        result = client.download_torrent(_indexer())

    assert result.created_in_client is True
    assert len(api.added) == 1
    assert api.added[0]["category"] == "MiraMedia"
    assert api.added[0]["urls"] == MAGNET
    assert api.added[0]["save_path"] == torrent_title_path_component(TITLE)
    assert api.create_category_calls == []
    assert api.logout_count >= 1


def test_download_uses_custom_category_when_already_present() -> None:
    custom = "MyLibrary"
    save_path = "/data/custom"
    api = StatefulFakeQbittorrentApi()
    api.categories[custom] = {"savePath": save_path}
    client = _make_client(api, category_name=custom, category_save_path=save_path)

    with _patch_hash():
        client.download_torrent(_indexer())

    assert len(api.added) == 1
    assert api.added[0]["category"] == custom
    assert api.create_category_calls == []
    assert api.edit_category_calls == []


def test_download_ensures_and_uses_newly_created_custom_category() -> None:
    custom = "OperatorChoice"
    save_path = "/torrents/operator"
    api = StatefulFakeQbittorrentApi()
    client = _make_client(api, category_name=custom, category_save_path=save_path)

    with _patch_hash():
        client.download_torrent(_indexer())

    assert api.create_category_calls == [(custom, save_path)]
    assert custom in api.categories
    assert api.categories[custom]["savePath"] == save_path
    assert len(api.added) == 1
    assert api.added[0]["category"] == custom


def test_failed_add_still_logs_out() -> None:
    api = StatefulFakeQbittorrentApi()

    def add_fail(**kwargs: object) -> str:
        _ = kwargs
        return "Not ok"

    api.torrents_add = add_fail  # type: ignore[method-assign]
    client = _make_client(api)

    with _patch_hash(), pytest.raises(RuntimeError, match="Failed to download torrent"):
        client.download_torrent(_indexer())

    assert api.logout_count >= 1


def test_successful_add_records_unknown_status_from_client() -> None:
    api = StatefulFakeQbittorrentApi()
    client = _make_client(api)

    with _patch_hash():
        result = client.download_torrent(_indexer())

    assert result.torrent.status == TorrentStatus.unknown
