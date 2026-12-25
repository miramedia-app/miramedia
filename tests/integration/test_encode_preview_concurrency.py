"""PostgreSQL concurrency tests for encode preview ownership."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from miramedia.auth.db import User
from miramedia.encode import preview_repository as repo
from miramedia.encode.models import EncodePreviewItem, EncodePreviewRun
from miramedia.encode.preflight_schemas import PreflightCounts, PreflightItem
from miramedia.movies.models import MovieFile  # noqa: F401
from miramedia.shows.models import EpisodeFile  # noqa: F401

pytestmark = pytest.mark.integration


async def _seed_user(session) -> uuid.UUID:
    user = User(
        email=f"preview-{uuid.uuid4()}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=True,
        is_verified=True,
    )
    session.add(user)
    await session.flush()
    return user.id


def test_global_active_uniqueness_under_simultaneous_create(
    make_session,
    run_async,
) -> None:
    async def _run() -> None:
        setup = make_session()
        owner = await _seed_user(setup)
        await setup.commit()
        await setup.close()

        barrier = asyncio.Barrier(2)

        async def create_one() -> object:
            session = make_session()
            try:
                await barrier.wait()
                await repo.create_preview(
                    session,
                    owner_user_id=owner,
                    kind=None,
                    limit_files=5,
                    time_budget_seconds=30.0,
                )
                await session.commit()
                return None
            except repo.PreviewConflictError as exc:
                await session.rollback()
                return exc
            finally:
                await session.close()

        results = await asyncio.gather(create_one(), create_one())
        conflicts = [r for r in results if isinstance(r, repo.PreviewConflictError)]
        assert len(conflicts) == 1

    run_async(_run())


def test_stale_claim_token_cannot_insert_items(make_session, run_async) -> None:
    async def _run() -> None:
        setup = make_session()
        owner = await _seed_user(setup)
        row = await repo.create_preview(
            setup,
            owner_user_id=owner,
            kind=None,
            limit_files=5,
            time_budget_seconds=30.0,
        )
        await setup.commit()
        preview_id = row.id
        await setup.close()

        claim_owner = uuid.uuid4()
        claim_session = make_session()
        claimed = await repo.try_claim(claim_session, claim_owner)
        await claim_session.commit()
        await claim_session.close()
        assert claimed is not None
        stale = uuid.uuid4()

        parsed = PreflightItem.model_validate(
            {
                "kind": "movie",
                "file_id": uuid.uuid4(),
                "disposition": "matches",
                "caveats": [
                    "embedded_subtitles_unknown",
                    "audio_channels_unknown",
                    "hardlink_not_detected",
                ],
            }
        )
        write = make_session()
        ok = await repo.persist_item(
            write,
            preview_id,
            stale,
            ordinal=0,
            item=parsed,
            counts=PreflightCounts(matches=1),
            processed_count=1,
        )
        await write.commit()
        await write.close()
        assert ok is False

        check = make_session()
        count = await check.scalar(select(func.count()).select_from(EncodePreviewItem))
        await check.close()
        assert count == 0

    run_async(_run())


def test_a_full_report_store_makes_room_for_a_new_preview(db, run_async) -> None:
    async def _run() -> None:
        owner = await _seed_user(db)
        now = datetime.now(UTC)
        db.add_all(
            EncodePreviewRun(
                owner_user_id=owner,
                limit_files=5,
                time_budget_seconds=30.0,
                queued_at=now,
                finished_at=now + timedelta(seconds=number),
                wrapper_status=None,
                engine_status="completed",
                counts={},
            )
            for number in range(repo.RETAINED_REPORT_ROWS)
        )
        await db.commit()
        for _ in range(2):
            run = await repo.create_preview(
                db,
                owner_user_id=owner,
                kind=None,
                limit_files=5,
                time_budget_seconds=30.0,
            )
            run.wrapper_status = "failed"
            run.finished_at = now + timedelta(minutes=5)
            await db.commit()

    run_async(_run())
