"""Regression: unknown seeders stay null through persistence."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.indexers.models import IndexerQueryResult as IndexerQueryResultRow
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.tokyotosho import TokyoToshoSite
from miramedia.movies.schemas import Movie

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def test_indexer_query_result_seeders_column_is_nullable() -> None:
    assert IndexerQueryResultRow.__table__.c.seeders.nullable is True


def test_repository_save_normalizes_overflow_seeders() -> None:
    huge = parse_seeders(2_147_483_648)
    assert huge == 2_147_483_647


@pytest.fixture
def tokyotosho() -> TokyoToshoSite:
    return TokyoToshoSite()


def test_tokyotosho_no_swarm_data_stays_none(tokyotosho: TokyoToshoSite) -> None:
    xml = (FIXTURES_DIR / "tokyotosho.xml").read_text()
    with patch.object(tokyotosho, "_fetch", return_value=xml):
        results = tokyotosho.search("harbor lanterns", "tv")

    assert results
    for result in results:
        assert result.seeders is None
        payload = result.model_dump()
        assert payload["seeders"] is None


def test_orm_row_accepts_null_seeders_from_schema_dump() -> None:
    result = IndexerQueryResult(
        title="Example",
        download_url="magnet:?xt=urn:btih:aabbccddeeff00112233445566778899aabbccdd",
        seeders=None,
        flags=[],
        size=1,
        usenet=False,
        age=0,
        indexer="tokyotosho",
    )
    data = result.model_dump()
    data["download_url"] = str(result.download_url)
    row = IndexerQueryResultRow(**data)
    assert row.seeders is None


@pytest.mark.anyio
async def test_save_results_persists_null_seeders_in_batch() -> None:
    session = MagicMock()
    session.add = MagicMock()
    scalars = MagicMock()
    scalars.all.return_value = []
    execute_result = MagicMock()
    execute_result.scalars.return_value = scalars
    session.execute = AsyncMock(return_value=execute_result)
    session.commit = AsyncMock()

    unknown = IndexerQueryResult(
        title="Harbor Lanterns S01 [1080p]",
        download_url="magnet:?xt=urn:btih:TEST2222TEST2222TEST2222TEST2222",
        seeders=None,
        flags=[],
        size=1_000_000,
        usenet=False,
        age=1,
        indexer="tokyotosho",
    )
    known = IndexerQueryResult(
        title="Some Movie 1080p",
        download_url="magnet:?xt=urn:btih:aabbccddeeff00112233445566778899aabbccdd",
        seeders=42,
        flags=[],
        size=2_000_000,
        usenet=False,
        age=2,
        indexer="yts",
    )

    repo = IndexerRepository(session)
    saved = await repo.save_results([unknown, known])

    assert saved == [unknown, known]
    assert session.add.call_count == 2
    persisted_unknown = session.add.call_args_list[0].args[0]
    assert isinstance(persisted_unknown, IndexerQueryResultRow)
    assert persisted_unknown.seeders is None


@pytest.mark.anyio
async def test_search_movie_save_with_unknown_seeders_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.indexers.backends.generic import GenericIndexer
    from miramedia.indexers.service import IndexerService

    xml = (FIXTURES_DIR / "tokyotosho.xml").read_text()
    site = TokyoToshoSite()

    class StubIndexer(GenericIndexer):
        def __init__(self) -> None:
            super().__init__("stub")

        def search(self, query: str, is_tv: bool) -> list[IndexerQueryResult]:  # noqa: ARG002
            return []

        def search_season(
            self, _query: str, _show: object, _season_number: int
        ) -> list[IndexerQueryResult]:
            return []

        def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
            with patch.object(site, "_fetch", return_value=xml):
                return site.search_movie(query, movie)

    saved_batches: list[list[IndexerQueryResult]] = []

    async def capture_save(
        results: list[IndexerQueryResult],
    ) -> list[IndexerQueryResult]:
        saved_batches.append(list(results))
        return results

    movie = Movie(
        name="Harbor Lanterns",
        year=2023,
        overview="",
        external_id="tt123",
        metadata_provider="native",
        imdb_id="tt123",
    )

    async def _noop_release(_db: object) -> None:
        return None

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        _noop_release,
    )

    repo = MagicMock(spec=IndexerRepository)
    repo.db = MagicMock()
    repo.save_results = AsyncMock(side_effect=capture_save)

    svc = IndexerService(indexer_repository=repo)
    svc.indexers = [StubIndexer()]
    svc._initialized = True
    results = await svc.search_movie(movie=movie)

    assert results
    assert any(r.seeders is None for r in results)
    assert saved_batches
    assert any(r.seeders is None for batch in saved_batches for r in batch)
