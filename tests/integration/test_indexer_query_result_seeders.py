"""Persist unknown seeder counts on indexer_query_result (nullable column)."""

from __future__ import annotations

import pytest

from miramedia.indexers.models import IndexerQueryResult as IndexerQueryResultRow
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerQueryResult

pytestmark = pytest.mark.integration


def test_save_results_persists_null_seeders(db, run_async) -> None:
    async def _run() -> None:
        repo = IndexerRepository(db)
        result = IndexerQueryResult(
            title="Unknown swarm Example 1080p",
            download_url=(
                "magnet:?xt=urn:btih:aabbccddeeff00112233445566778899aabbccdd"
            ),
            seeders=None,
            flags=[],
            size=1_000_000,
            usenet=False,
            age=1,
            indexer="tokyotosho",
        )
        saved = await repo.save_results([result])
        assert len(saved) == 1

        row = await db.get(IndexerQueryResultRow, saved[0].id)
        assert row is not None
        assert row.seeders is None

    run_async(_run())
