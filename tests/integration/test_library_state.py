"""The stored state of the library follows adds, skips, and refreshes."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.media_inventory import MediaFileInventory, delete_orphan_inventory
from miramedia.media_state import ProgressStatus, refresh_media_state
from miramedia.shows.models import Show
from miramedia.shows.repository import ShowRepository
from tests.integration.builders import insert_movie_file
from tests.integration.test_show_movie_repositories import _make_show_schema

pytestmark = pytest.mark.integration


def test_a_new_show_keeps_its_metadata_and_status(db, run_async) -> None:
    async def _run() -> None:
        repo = ShowRepository(db)
        schema = _make_show_schema()
        schema.genres, schema.cast = ["Horror"], ["Max Schreck"]
        schema.vote_average, schema.content_rating = 7.9, "PG"
        schema.alternative_titles = ["Eine Symphonie des Grauens"]
        saved = await repo.save_show(schema)
        await refresh_media_state(db, show_id=saved.id)
        await db.commit()

        assert (saved.library, saved.vote_average) == ("Default", 7.9)
        assert (saved.genres, saved.cast) == (["Horror"], ["Max Schreck"])
        assert saved.content_rating == "PG"

        async def _found(**filters: Any) -> bool:
            rows, _ = await repo.get_shows_paginated(limit=10_000, **filters)
            return any(row.id == saved.id for row in rows)

        assert await _found(query="symphonie des")
        assert await _found(statuses=["none"])
        await repo.update_episodes_skipped_bulk(
            [e.id for s in saved.seasons for e in s.episodes], skipped=True
        )
        await refresh_media_state(db, show_id=saved.id)
        await db.commit()
        db.expire_all()
        row = await db.get(Show, saved.id)
        assert row.list_progress_status == ProgressStatus.skipped
        assert await _found(statuses=["skipped"])
        assert not await _found(statuses=["none"])

    run_async(_run())


def test_a_failed_refresh_waits_only_for_its_backoff(db, run_async) -> None:
    async def _run() -> None:
        repo = ShowRepository(db)
        saved = await repo.save_show(_make_show_schema())
        now = datetime.now(UTC)
        week_ago = now - timedelta(days=7)

        async def _due() -> bool:
            ids = await repo.get_show_ids_due_for_metadata(
                older_than=week_ago, limit=10_000
            )
            return saved.id in ids

        assert await _due()
        await repo.mark_metadata_failure(saved.id, now + timedelta(hours=1))
        assert not await _due()
        await repo.mark_metadata_failure(saved.id, now - timedelta(seconds=1))
        assert await _due()
        await repo.stamp_metadata_check(saved.id)
        assert not await _due()

    run_async(_run())


def test_two_adds_of_one_title_take_turns(run_async, integration_engine) -> None:
    async def _run() -> None:
        imdb = f"tt{uuid.uuid4().int % 10**8}"
        async with (
            AsyncSession(integration_engine) as first,
            AsyncSession(integration_engine) as second,
        ):
            await ShowRepository(first).lock_title(imdb)
            waiting = asyncio.create_task(ShowRepository(second).lock_title(imdb))
            await asyncio.sleep(0.2)
            assert not waiting.done()
            await first.commit()
            await asyncio.wait_for(waiting, 5)

    run_async(_run())


def test_known_paths_of_deleted_files_are_removed(db, run_async) -> None:
    async def _run() -> None:
        _, row = await insert_movie_file(db)
        kept, lost = (
            MediaFileInventory(file_id=file_id, path=f"/m/{uuid.uuid4()}")
            for file_id in (row.id, uuid.uuid4())
        )
        db.add_all([kept, lost])
        await db.flush()
        await delete_orphan_inventory(db)
        ids = (
            await db.execute(
                select(MediaFileInventory.id).where(
                    MediaFileInventory.id.in_([kept.id, lost.id])
                )
            )
        ).scalars()
        assert list(ids) == [kept.id]

    run_async(_run())
