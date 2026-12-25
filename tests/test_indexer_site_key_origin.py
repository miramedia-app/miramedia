"""A stored indexer API key stays with the servers that the site already uses."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from miramedia.exceptions import BadRequestError
from miramedia.indexers.mirror_state import MirrorRuleError
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerSiteUpdate, MirrorEntry

OLD = "https://indexer.example/api"
NEW = "https://other.example/api"


def _site(api_key: str = "stored-key") -> IndexerSite:
    return IndexerSite(
        id=uuid4(),
        name="Example",
        site_type="torznab",
        url=OLD,
        available_urls=[OLD],
        mirrors=[{"url": OLD, "enabled": True, "source": "user"}],
        api_key=api_key,
        supports_tv=True,
        supports_movies=True,
        categories_tv="5000",
        categories_movies="2000",
        cloudflare_protected=False,
        enabled=True,
        is_preloaded=False,
        priority=100,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _update(site: IndexerSite, data: IndexerSiteUpdate) -> AsyncMock:
    db = SimpleNamespace(
        get=AsyncMock(return_value=site), commit=AsyncMock(), refresh=AsyncMock()
    )
    asyncio.run(IndexerRepository(db).update_site(site.id, data))
    return db.commit


def _mirrors(*urls: str) -> list[MirrorEntry]:
    return [MirrorEntry(url=url, enabled=True, source="user") for url in urls]


@pytest.mark.parametrize(
    "data",
    [
        IndexerSiteUpdate(url=NEW),
        IndexerSiteUpdate(url="http://indexer.example/api"),
        IndexerSiteUpdate(available_urls=[OLD, NEW]),
        IndexerSiteUpdate(mirrors=_mirrors(OLD, NEW)),
    ],
)
def test_new_server_needs_the_key_again(data: IndexerSiteUpdate) -> None:
    with pytest.raises(MirrorRuleError, match="API key"):
        _update(_site(), data)


@pytest.mark.parametrize(
    ("api_key", "data"),
    [
        ("stored-key", IndexerSiteUpdate(url=NEW, api_key="entered-key")),
        ("stored-key", IndexerSiteUpdate(url=NEW, api_key="")),
        ("stored-key", IndexerSiteUpdate(url="https://indexer.example/api/v2")),
        ("stored-key", IndexerSiteUpdate(name="Renamed")),
        ("", IndexerSiteUpdate(url=NEW)),
    ],
)
def test_other_changes_are_saved(api_key: str, data: IndexerSiteUpdate) -> None:
    _update(_site(api_key), data).assert_awaited_once()


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://192.168.1.10:9117/api", True),
        ("http://jackett:9117/api", True),
        ("file:///etc/passwd", False),
        ("ftp://indexer.example/api", False),
        ("https://", False),
        ("http://host:port/api", False),
        ("http://169.254.169.254/latest/meta-data", False),
        ("http://[::ffff:169.254.169.254]/", False),
    ],
)
def test_a_torznab_address_must_be_a_web_server(url: str, ok: bool) -> None:
    site = _site(api_key="")
    if ok:
        _update(site, IndexerSiteUpdate(url=url)).assert_awaited_once()
        return
    with pytest.raises(BadRequestError):
        _update(site, IndexerSiteUpdate(url=url))
