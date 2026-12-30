"""A live search result can lose permission before an add reaches the client."""

from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.exceptions import NotFoundError
from miramedia.indexers import catalog
from miramedia.indexers.backends.site_search import stamp
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.sites.yts import YtsSite
from miramedia.torrents import inspection
from miramedia.torrents.recovery_review import prepare_title_review
from miramedia.torrents.schemas import MediaType, UnifiedDownloadRequest
from tests.fakes.db import FakeDb
from tests.test_reused_download_cleanup import MAGNET, _build_harness, _indexer_result


class SourceDb(FakeDb):
    def __init__(self):
        self.site = YtsSite()
        self.site.site_id = uuid4()
        self.site.config_revision = 7
        self.enabled = True
        self.result = _indexer_result("Sintel.2010.1080p")
        self.result.download_url = "https://example.invalid/file.torrent"
        stamp(self.site, [self.result])

    async def get(self, _model, key):
        assert self.result.id == key
        return self.result.model_copy()

    async def scalar(self, statement):
        query = statement.compile(dialect=postgresql.dialect())
        assert "indexer_site.enabled IS true" in str(query)
        assert query.params["id_1"] == self.site.site_id
        return self.site.config_revision if self.enabled else None


@pytest.mark.anyio
async def test_selection_rechecks_the_revision_but_pending_jobs_remain_readable():
    db = SourceDb()
    repo = IndexerRepository(cast(AsyncSession, db))
    selected = await repo.get_result(db.result.id)
    assert selected.source_config_revision == 7
    assert "source_config_revision" not in selected.model_dump()
    db.site.config_revision += 1
    with pytest.raises(NotFoundError):
        await repo.get_result(selected.id)
    pending = await repo.get_result(selected.id, for_recovery=True)
    assert pending.source_config_revision == 7

    # Deletion clears the site FK. The retained revision prevents treating
    # its old download URL like an upload or an unbound legacy result.
    db.result.source_site_id = None
    with pytest.raises(NotFoundError):
        await repo.get_result(selected.id)
    deleted = await repo.get_result(selected.id, for_recovery=True)
    assert deleted.source_site_id is None
    assert deleted.source_config_revision == 7
    db.result.source_config_revision = None
    assert (await repo.get_result(selected.id)).id == selected.id


@pytest.mark.anyio
@pytest.mark.parametrize("revocation", ["disabled", "deleted", "changed"])
async def test_revoked_source_cannot_fetch_a_url_or_start_an_add(
    monkeypatch, revocation
):
    db = SourceDb()
    harness = _build_harness()
    harness.torrent_repo.db = db
    if revocation == "deleted":
        db.result.source_site_id = None
    elif revocation == "changed":
        db.site.config_revision += 1
    else:
        db.enabled = False

    def refuse_fetch(*_args, **_kwargs):
        pytest.fail("The revoked source must not receive a request")

    monkeypatch.setattr(inspection, "_guarded_fetch_torrent", refuse_fetch)
    body = UnifiedDownloadRequest(
        media_type=MediaType.movie, media_id=uuid4(), indexer_result_id=db.result.id
    )
    with pytest.raises(NotFoundError):
        await harness.service.download(
            db.result, media_type=body.media_type, media_id=body.media_id
        )
    db.result.title = "Sintel.2010.setup.exe"
    with pytest.raises(NotFoundError):
        await prepare_title_review(body, db.result, uuid4(), harness.service)
    assert not harness.client.payloads
    assert not harness.torrent_repo.acquisitions.rows


@pytest.mark.anyio
@pytest.mark.parametrize("change_during", ["inspection", "library_move"])
async def test_source_change_before_dispatch_stops_the_add(monkeypatch, change_during):
    db = SourceDb()
    harness = _build_harness()
    harness.torrent_repo.db = db

    def fetch(*_args, **_kwargs):
        if change_during == "inspection":
            db.site.config_revision += 1
        return MAGNET

    async def move_library():
        assert change_during == "library_move"
        db.site.config_revision += 1

    monkeypatch.setattr(catalog, "enabled", lambda: False)
    monkeypatch.setattr(inspection, "_guarded_fetch_torrent", fetch)
    with pytest.raises(NotFoundError):
        await harness.service.download(
            db.result,
            media_type=MediaType.movie,
            media_id=uuid4(),
            apply_reviewed_library=move_library,
        )
    assert db.site.config_revision == 8
    assert not harness.client.payloads
    assert all(
        row.operation_key is None
        for row in harness.torrent_repo.acquisitions.rows.values()
    )
