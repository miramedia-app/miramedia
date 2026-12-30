"""Tests for preloaded indexer site seeding."""

from __future__ import annotations

from typing import cast
from unittest.mock import patch
from uuid import NAMESPACE_DNS, uuid5

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.indexers.models import IndexerSite
from miramedia.indexers.schemas import IndexerSiteId
from miramedia.indexers.seed import _preloaded_id, seed_preloaded_sites
from miramedia.indexers.sites.x1337 import X1337Site
from miramedia.indexers.sites.yts import YtsSite


class _FakeSession:
    def __init__(self) -> None:
        self._sites: dict[IndexerSiteId, IndexerSite] = {}
        self.added: list[IndexerSite] = []
        self.committed = False

    async def get(
        self, _model: type[IndexerSite], site_id: IndexerSiteId, **_kwargs: object
    ) -> IndexerSite | None:
        return self._sites.get(site_id)

    def add(self, site: IndexerSite) -> None:
        self.added.append(site)
        self._sites[IndexerSiteId(site.id)] = site

    async def delete(self, site: IndexerSite) -> None:
        self._sites.pop(IndexerSiteId(site.id), None)

    async def commit(self) -> None:
        self.committed = True


def _seeded_urls(site_cls: type) -> list[str]:
    default_url = getattr(site_cls, "url", "")
    extra_urls = list(getattr(site_cls, "available_urls", []) or [])
    seeded: list[str] = []
    for url in [default_url, *extra_urls]:
        if url and url not in seeded:
            seeded.append(url)
    return seeded


@pytest.mark.anyio
async def test_new_install_enables_1337x() -> None:
    db = _FakeSession()
    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    by_name = {site.name: site for site in db.added}
    assert by_name["1337x"].enabled is True
    assert by_name["1337x"].url == X1337Site.url
    assert by_name["1337x"].supports_tv is True
    assert "bittorrented" not in by_name
    assert by_name["1337x"].available_urls == _seeded_urls(X1337Site)
    assert db.committed is True


_NEW_2026_11_SITES = {
    "knaben": False,
    "torrentscsv": False,
    "uindex": True,
    "torrentdownload": False,
    "showrss": False,
    "tokyotosho": False,
    "nekobt": False,
    "subsplease": False,
}


@pytest.mark.anyio
async def test_new_install_seeds_new_sites_enabled() -> None:
    db = _FakeSession()
    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    by_name = {site.name: site for site in db.added}
    for name, cloudflare in _NEW_2026_11_SITES.items():
        assert by_name[name].enabled is True, name
        assert by_name[name].cloudflare_protected is cloudflare, name
    assert by_name["showrss"].supports_movies is False


@pytest.mark.anyio
async def test_repeat_seeding_is_idempotent() -> None:
    db = _FakeSession()
    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))
        first_count = len(db.added)
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert len(db.added) == first_count


@pytest.mark.anyio
async def test_existing_site_preserves_enabled_and_url() -> None:
    db = _FakeSession()
    site_id = _preloaded_id("1337x")
    existing = IndexerSite(
        id=site_id,
        name="1337x",
        site_type="native",
        url="https://custom-mirror.example",
        available_urls=["https://custom-mirror.example"],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=True,
        enabled=False,
        is_preloaded=True,
    )
    db._sites[site_id] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert existing.enabled is False
    assert existing.url == "https://custom-mirror.example"
    merged = list(existing.available_urls or [])
    for url in _seeded_urls(X1337Site):
        assert url in merged


@pytest.mark.anyio
async def test_existing_site_merges_new_mirror_urls_only() -> None:
    db = _FakeSession()
    site_id = _preloaded_id("1337x")
    existing = IndexerSite(
        id=site_id,
        name="1337x",
        site_type="native",
        url="https://1337x.to",
        available_urls=["https://1337x.to"],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=True,
        enabled=True,
        is_preloaded=True,
    )
    db._sites[site_id] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert existing.available_urls == _seeded_urls(X1337Site)


@pytest.mark.anyio
async def test_existing_site_keeps_disabled_and_reordered_mirrors() -> None:
    db = _FakeSession()
    site_id = _preloaded_id("1337x")
    # User disabled 1337x.to and reordered 1337x.st to the front.
    existing = IndexerSite(
        id=site_id,
        name="1337x",
        site_type="native",
        url="https://1337x.st",
        available_urls=["https://1337x.st"],
        mirrors=[
            {"url": "https://1337x.st", "enabled": True, "source": "seeded"},
            {"url": "https://1337x.to", "enabled": False, "source": "seeded"},
            {"url": "https://my-mirror.example", "enabled": True, "source": "user"},
        ],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=True,
        enabled=True,
        is_preloaded=True,
    )
    db._sites[site_id] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    by_url = {m["url"]: m for m in existing.mirrors}
    # disable + reorder + user mirror all survive
    assert by_url["https://1337x.to"]["enabled"] is False
    assert by_url["https://my-mirror.example"]["source"] == "user"
    assert existing.mirrors[0]["url"] == "https://1337x.st"
    # new code mirrors were appended (enabled)
    assert "https://x1337x.eu" in by_url
    # disabled seeded mirror is excluded from the live list
    assert "https://1337x.to" not in existing.available_urls
    assert "https://my-mirror.example" in existing.available_urls


@pytest.mark.anyio
async def test_retired_site_row_is_deleted() -> None:
    db = _FakeSession()
    tg_id = _preloaded_id("torrentgalaxy")
    db._sites[tg_id] = IndexerSite(
        id=tg_id,
        name="torrentgalaxy",
        site_type="native",
        url="https://torrentgalaxy.one",
        available_urls=["https://torrentgalaxy.one"],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=False,
        enabled=True,
        is_preloaded=True,
    )

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert tg_id not in db._sites
    assert "torrentgalaxy" not in {s.name for s in db.added}


def test_preloaded_ids_are_deterministic() -> None:
    assert _preloaded_id("1337x") == IndexerSiteId(
        uuid5(NAMESPACE_DNS, "preloaded.1337x")
    )
    assert _preloaded_id("yts") == IndexerSiteId(uuid5(NAMESPACE_DNS, "preloaded.yts"))


@pytest.mark.anyio
async def test_new_install_seeds_yts_mirrors_without_overwriting_active_url() -> None:
    db = _FakeSession()
    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    yts = next(site for site in db.added if site.name == "yts")
    assert yts.url == YtsSite.url
    assert yts.available_urls == _seeded_urls(YtsSite)
    assert "https://yts.gg" in yts.available_urls


def _existing_1337x(url: str, mirrors: list[dict]) -> IndexerSite:
    return IndexerSite(
        id=_preloaded_id("1337x"),
        name="1337x",
        site_type="native",
        url=url,
        available_urls=[m["url"] for m in mirrors if m["enabled"]],
        mirrors=mirrors,
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=True,
        enabled=True,
        is_preloaded=True,
    )


@pytest.mark.anyio
async def test_retired_bittorrented_row_is_deleted() -> None:
    db = _FakeSession()
    site_id = _preloaded_id("bittorrented")
    db._sites[site_id] = IndexerSite(
        id=site_id,
        name="bittorrented",
        site_type="native",
        url="https://bittorrented.com",
        available_urls=["https://bittorrented.com"],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=False,
        enabled=True,
        is_preloaded=True,
    )

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert site_id not in db._sites


@pytest.mark.anyio
async def test_retired_mirror_is_deleted_and_others_kept() -> None:
    db = _FakeSession()
    existing = _existing_1337x(
        "https://1337x.to",
        [
            {"url": "https://1337x.to", "enabled": True, "source": "seeded"},
            {"url": "https://1337xx.to", "enabled": True, "source": "seeded"},
            {"url": "https://my-mirror.example", "enabled": False, "source": "user"},
        ],
    )
    db._sites[IndexerSiteId(existing.id)] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    urls = [m["url"] for m in existing.mirrors]
    assert "https://1337xx.to" not in urls
    assert "https://1337xx.to" not in existing.available_urls
    assert urls[:2] == ["https://1337x.to", "https://my-mirror.example"]
    assert existing.url == "https://1337x.to"


@pytest.mark.anyio
async def test_active_retired_mirror_moves_to_first_enabled_mirror() -> None:
    db = _FakeSession()
    existing = _existing_1337x(
        "https://1337xx.to",
        [
            {"url": "https://1337xx.to", "enabled": True, "source": "seeded"},
            {"url": "https://1337x.to", "enabled": False, "source": "seeded"},
            {"url": "https://1337x.st", "enabled": True, "source": "seeded"},
        ],
    )
    existing.config_revision = 7
    db._sites[IndexerSiteId(existing.id)] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))
        assert existing.config_revision == 8
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert existing.config_revision == 8
    assert existing.url == "https://1337x.st"
    assert existing.available_urls[0] == "https://1337x.st"
    assert "https://1337x.to" not in existing.available_urls


@pytest.mark.anyio
async def test_active_retired_mirror_reenables_default_when_none_enabled() -> None:
    db = _FakeSession()
    mirrors = [{"url": "https://1337xx.to", "enabled": True, "source": "seeded"}]
    mirrors += [
        {"url": url, "enabled": False, "source": "seeded"}
        for url in _seeded_urls(X1337Site)
    ]
    existing = _existing_1337x("https://1337xx.to", mirrors)
    db._sites[IndexerSiteId(existing.id)] = existing

    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))

    assert existing.url == X1337Site.url
    assert existing.available_urls == [X1337Site.url]


@pytest.mark.anyio
@pytest.mark.parametrize("slug", ["therarbg", "internetarchive"])
async def test_qualified_movie_sites_keep_admin_edits_and_custom_endpoint(
    slug: str,
) -> None:
    from miramedia.indexers.sites import get_preloaded_sites

    db = _FakeSession()
    primary = get_preloaded_sites()[slug].url
    custom = IndexerSite(
        id=_preloaded_id("custom-" + slug),
        name=slug,
        site_type="torznab",
        url=primary,
        api_key="private",
    )
    db.add(custom)
    with patch("miramedia.indexers.seed.invalidate_native_indexer"):
        await seed_preloaded_sites(cast(AsyncSession, db))
        site = db._sites[_preloaded_id(slug)]
        assert site.enabled
        assert site.supports_movies
        assert not site.supports_tv
        assert site.url == primary
        assert site.site_type == "native"
        site.enabled = False
        site.priority = 35
        site.url = "https://owner.example"
        site.mirrors = [
            {"url": site.url, "enabled": True, "source": "user"},
            {"url": primary, "enabled": False, "source": "seeded"},
        ]
        site.available_urls = [site.url]
        await seed_preloaded_sites(cast(AsyncSession, db))
    assert [row for row in db.added if row.name == slug] == [custom, site]
    assert custom.api_key == "private"
    assert not site.enabled
    assert site.priority == 35
    assert site.url == "https://owner.example"
    assert site.available_urls == [site.url]
