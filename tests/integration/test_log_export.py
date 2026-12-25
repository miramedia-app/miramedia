"""The log export reads pages and holds no connection between them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401 -- relationship targets
from miramedia.logs import repository as log_repository
from miramedia.logs.models import ActivityLog

pytestmark = pytest.mark.integration

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_export_gives_each_row_once_and_releases(
    make_session, run_async, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_repository, "_EXPORT_PAGE_SIZE", 2)

    async def run() -> None:
        async with make_session() as db:
            db.add_all(
                # Rows 0 to 2 have the same time.
                ActivityLog(
                    timestamp=NOW + timedelta(seconds=max(0, n - 2)),
                    level="INFO",
                    module="export-test",
                    message=str(n),
                )
                for n in range(5)
            )
            await db.commit()
            repo = log_repository.LogRepository(db)

            messages = []
            async for row in repo.iter_filtered(module="export-test"):
                assert not db.in_transaction()
                messages.append(row.message)
            assert messages[:2] == ["4", "3"]
            assert sorted(messages) == ["0", "1", "2", "3", "4"]

            limited = [
                row
                async for row in repo.iter_filtered(module="export-test", max_rows=3)
            ]
            assert len(limited) == 3

    run_async(run())
