"""DB-free catalog intake, scope, conflict and cleanup tests."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.indexers import catalog
from miramedia.indexers.catalog_models import ReleaseObservation
from miramedia.indexers.config import NativeIndexerConfig
from miramedia.indexers.release_filters import ReleaseFilter
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerQueryResult
from tests.fakes.repositories import make_movie

NOW = datetime(2026, 12, 1, tzinfo=UTC)
MEDIA = UUID(int=1)
SITE = UUID(int=2)
OTHER_SITE = UUID(int=3)


def _release(value: int = 1, **changes: object) -> IndexerQueryResult:
    row = IndexerQueryResult(
        title="Sintel.2010.1080p.x264",
        size=1_200_000_000,
        seeders=None,
        flags=[],
        indexer="Demo",
        source_site_id=SITE,
        source_config_revision=1,
        usenet=False,
        age=2,
        download_url=f"magnet:?xt=urn:btih:{value:040x}&dn=Sintel",
    )
    return row.model_copy(update=changes)


def _rows(*items):
    return catalog._observation_rows(
        items,
        media_type="movie",
        media_id=MEDIA,
        observed_at=NOW,
    )


def test_public_rows_have_scope_and_no_credentials() -> None:
    item = _release()
    duplicate = _release(seeders=9)
    other = _release(source_site_id=OTHER_SITE)
    rows = _rows(item, duplicate, other)
    assert len(rows) == 2
    assert rows[0]["seeders"] == 9
    assert rows[1]["seeders"] is None
    assert {r["site_id"] for r in rows} == {SITE, OTHER_SITE}
    assert rows[0]["first_seen"] == rows[0]["last_seen"] == NOW
    assert rows[0]["published_at"] == NOW - timedelta(days=2)
    assert rows[0]["id"] != item.id
    assert rows[0]["quality"] == "fullhd"
    assert rows[0]["source_config_revision"] == 1
    assert "magnet:" not in str(rows)
    columns = set(ReleaseObservation.__table__.columns.keys())
    assert not {"download_url", "path", "magnet", "api_key", "query"} & columns
    (fk,) = ReleaseObservation.__table__.c.site_id.foreign_keys
    assert fk.ondelete == "CASCADE"


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "Sintel/2010"},
        {"title": "Sintel token=example"},
        {"title": "Sintel.2010.setup.exe"},
        {"title": "a" * 513},
        {"flags": ["private"]},
        {"source_site_id": None},
        {"source_site_id": "unknown"},
        {"source_config_revision": None},
        {"size": 2**63},
        {"usenet": True},
        {"download_url": "https://example.invalid/demo.torrent"},
        {"download_url": "magnet:?xt=urn:btih:" + "0" * 40},
    ],
)
def test_unsafe_or_unresolved_metadata_is_not_admitted(changes) -> None:
    assert _rows(_release(**changes)) == []


def test_upsert_advances_only_newer_observations_and_preserves_action_evidence() -> (
    None
):
    statement = catalog._upsert(_rows(_release()))
    sql = str(statement.compile(dialect=postgresql.dialect()))
    update = sql.partition("DO UPDATE SET")[2]
    assert "ON CONFLICT ON CONSTRAINT uq_release_observation_scope" in sql
    assert "WHERE release_observation.last_seen < excluded.last_seen" in update
    assert "seeders = excluded.seeders" in update
    assert "source_config_revision = excluded.source_config_revision" in update
    assert "revision = (release_observation.revision +" in update
    assert "first_seen" not in update
    assert "payload_evidence" not in update
    assert "lease_owner" not in update


class _Rows:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return self

    def all(self):
        return self.values


class _CatalogSession:
    """Stateful fake of only the PostgreSQL statements used by catalog writes."""

    def __init__(self, *, rows=0, size=0):
        self.budget = SimpleNamespace(paused=False)
        self.count = rows
        self.size = size
        self.allowed = {SITE}
        self.site_revision = 1
        self.blocked: set[str] = set()
        self.inserted: list[str] = []
        self.removed: list[UUID] = []
        self.actions = []

    @property
    def session(self) -> AsyncSession:
        return cast(AsyncSession, self)

    async def scalar(self, _statement):
        return self.budget.paused

    async def scalars(self, statement):
        query = statement.compile(dialect=postgresql.dialect())
        sql = str(query)
        if sql.startswith("DELETE"):
            assert "FROM movie" in sql
            assert "FROM show" in sql or 'FROM "show"' in sql
            assert "release_observation.last_seen <" in sql
            limit = query.params["param_1"]
            deleted, self.removed = self.removed[:limit], self.removed[limit:]
            self.count -= len(deleted)
            return _Rows(deleted)
        raise AssertionError(sql)

    async def execute(self, statement):
        query = statement.compile(dialect=postgresql.dialect())
        sql = str(query)
        if "FROM release_catalog_budget" in sql:
            assert "FOR UPDATE" in sql
            return SimpleNamespace(scalar_one=lambda: self.budget)
        if "FROM indexer_site" in sql:
            assert "indexer_site.enabled IS true" in sql
            assert "indexer_site.is_preloaded IS true" in sql
            assert "indexer_site.api_key =" in sql
            assert "movie.id =" in sql
            assert query.params["site_type_1"] == "native"
            assert "FOR SHARE" in sql
            return _Rows([(site, self.site_revision) for site in self.allowed])
        if "pg_total_relation_size" in sql:
            return SimpleNamespace(one=lambda: (self.count, self.size))
        if "FROM torrent_block" in sql:
            return _Rows(self.blocked)
        if "FROM indexer_query_result" in sql:
            return _Rows([item.id for item in self.actions])
        assert sql.startswith("INSERT INTO release_observation")
        hashes = [v for k, v in query.params.items() if k.startswith("info_hash_m")]
        self.count += len(hashes)
        self.inserted.extend(hashes)
        return None

    @asynccontextmanager
    async def begin_nested(self):
        yield

    def add(self, row):
        self.actions.append(row)

    async def flush(self):
        pass

    async def commit(self):
        pass


async def _write(db, *rows):
    await catalog._write(db, rows, media_type="movie", media_id=MEDIA, observed_at=NOW)


@pytest.mark.anyio
async def test_only_bound_live_public_sources_can_write(monkeypatch) -> None:
    db = _CatalogSession()
    db.blocked = {f"{3:040x}"}
    await _write(
        db, _release(), _release(), _release(2, source_site_id=OTHER_SITE), _release(3)
    )
    assert db.inserted == [f"{1:040x}"]
    db.allowed.clear()
    await _write(db, _release(4))
    assert db.count == 1
    assert not NativeIndexerConfig().release_catalog
    monkeypatch.setattr(catalog, "enabled", lambda: False)
    await catalog.observe_feed(
        db.session, site_id=SITE, media_type="movie", media_id=MEDIA, result=_release(4)
    )
    assert db.count == 1
    db.allowed.add(SITE)
    monkeypatch.setattr(catalog, "enabled", lambda: True)
    await catalog.observe_feed(
        db.session,
        site_id=SITE,
        media_type="movie",
        media_id=MEDIA,
        result=_release(4, source_site_id=None),
        published_at=NOW,
    )
    assert db.inserted == [f"{1:040x}", f"{4:040x}"]


@pytest.mark.anyio
async def test_feed_observation_keeps_the_revision_used_to_poll(monkeypatch) -> None:
    from miramedia.feeds.poller import FeedPollResult
    from miramedia.indexers.schemas import IndexerSiteRead
    from tests.test_feed_service import _envelope, _service, _source

    site = IndexerSiteRead.model_construct(id=SITE, config_revision=7, priority=10)
    claim = _source(backend="native", indexer_key=str(SITE))
    service = _service()
    response = FeedPollResult(envelopes=[_envelope()])
    monkeypatch.setattr(catalog.database, "SessionLocalBackground", None)
    monkeypatch.setattr(service, "_fetch_source", lambda *_args: response)
    poll = await service._read_site(claim, site)
    assert poll is not None
    (row,) = _rows(poll.envelopes[0].result)
    assert (row["site_id"], row["source_config_revision"]) == (SITE, 7)


@pytest.mark.anyio
async def test_settings_change_while_waiting_rejects_old_live_and_feed_rows(
    monkeypatch,
) -> None:
    db = _CatalogSession()
    lock = catalog._lock_budget

    async def wait_for_budget(session):
        session.site_revision = 3
        return await lock(session)

    monkeypatch.setattr(catalog, "_lock_budget", wait_for_budget)
    monkeypatch.setattr(catalog, "enabled", lambda: True)
    await _write(db, _release())
    await catalog.observe_feed(
        db.session, site_id=SITE, media_type="movie", media_id=MEDIA, result=_release(2)
    )
    assert not db.inserted
    await _write(db, _release(seeders=99), _release(source_config_revision=3))
    assert db.inserted == [f"{1:040x}"]


@pytest.mark.anyio
async def test_row_budget_cannot_be_exceeded_by_one_large_batch() -> None:
    db = _CatalogSession(rows=catalog.MAX_ROWS - 1)
    await _write(db, _release(), _release(2))
    assert db.inserted == [f"{1:040x}"]
    assert db.count == catalog.MAX_ROWS
    assert db.budget.paused
    db.count = catalog.MAX_ROWS // 2
    await _write(db, _release(3))
    assert db.inserted == [f"{1:040x}"]
    await catalog.cleanup_catalog(db.session)
    await _write(db, _release(4))
    assert db.inserted == [f"{1:040x}", f"{4:040x}"]


@pytest.mark.anyio
async def test_cleanup_measures_relation_size_even_after_opt_out(monkeypatch) -> None:
    db = _CatalogSession(rows=1500, size=catalog.MAX_BYTES)
    await _write(db, _release())
    assert not db.inserted
    assert db.budget.paused
    db.removed = [uuid4() for _ in range(501)]
    monkeypatch.setattr(catalog, "enabled", lambda: False)
    assert await catalog.cleanup_catalog(db.session) == 500
    assert db.budget.paused
    db.size = catalog.MAX_BYTES * 9 // 10
    assert await catalog.cleanup_catalog(db.session) == 1
    assert db.budget.paused
    db.size = catalog.MAX_BYTES // 2
    assert await catalog.cleanup_catalog(db.session) == 0
    assert not db.budget.paused


@pytest.mark.anyio
async def test_optional_names_stop_first_under_storage_pressure(monkeypatch) -> None:
    cfg = NativeIndexerConfig(
        enabled=True, release_catalog=True, catalog_file_names=True
    )
    config = SimpleNamespace(indexers=SimpleNamespace(native=cfg))
    monkeypatch.setattr(catalog, "MiraMediaConfig", lambda: config)
    db = _CatalogSession()
    assert await catalog.file_indexing_enabled(db.session)
    db.count = 20_000
    assert not await catalog.file_indexing_enabled(db.session)
    await _write(db, _release())
    assert db.count == 20_001
    cfg.catalog_file_names = False
    db.count = 0
    assert not await catalog.file_indexing_enabled(db.session)


@pytest.mark.anyio
async def test_repository_saves_every_distinct_action_id_without_presentation_keys() -> (
    None
):
    first = _release(group_id=uuid4(), id_matched=True, source_config_revision=7)
    second = _release(group_id=first.group_id)
    db = _CatalogSession()
    repo = IndexerRepository(db.session)
    await repo.save_results([first, second, first])
    await repo.save_results([second])
    assert [row.id for row in db.actions] == [first.id, second.id]
    assert db.actions[0].source_site_id == SITE
    assert db.actions[0].source_config_revision == 7
    assert not hasattr(db.actions[0], "group_id")
    assert not hasattr(db.actions[0], "id_matched")


@pytest.mark.anyio
async def test_catalog_failure_preserves_live_results_and_selector(monkeypatch) -> None:
    @asynccontextmanager
    async def failed_session():
        raise RuntimeError
        yield

    monkeypatch.setattr(catalog, "enabled", lambda: True)
    monkeypatch.setattr(catalog.database, "background_session", failed_session)
    movie = make_movie(name="Sintel", year=2010)
    a = _release(seeders=42, source_site_id=OTHER_SITE, indexer="Other")
    b = _release(seeders=1)
    assert await catalog.finalize_results([a, b], movie) == [a]
    assert await catalog.finalize_results(
        [a, b], movie, local_filter=ReleaseFilter(source="Demo")
    ) == [b]
