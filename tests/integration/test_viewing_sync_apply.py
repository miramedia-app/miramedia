"""Viewing sync against PostgreSQL: proposals, optional writes, and repeated runs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select

from miramedia.config import MiraMediaConfig
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.viewing_sync.models import ViewingSyncProposal, ViewingSyncRun
from miramedia.viewing_sync.repository import ViewingSyncRepository
from miramedia.viewing_sync.service import ViewingSyncService

pytestmark = pytest.mark.integration

_PLAYED = "2026-01-10T12:00:00Z"
_PLAYED_AT = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


async def _seed(db) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]:
    from miramedia.auth.db import User
    from miramedia.file_status import ImportOutcome
    from miramedia.movies.models import Movie, MovieFile
    from miramedia.torrents.schemas import Quality

    user_id, movie_id, file_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    tmdb = uuid.uuid4().hex
    db.add_all(
        [
            User(
                id=user_id,
                email=f"{user_id.hex}@test.local",
                hashed_password="x",
                is_active=True,
                is_superuser=False,
                is_verified=True,
            ),
            Movie(
                id=movie_id,
                external_id=tmdb,
                metadata_provider="tmdb",
                name="Viewing Sync Movie",
                overview="",
                year=2026,
            ),
        ]
    )
    await db.flush()
    db.add(
        MovieFile(
            id=file_id,
            movie_id=movie_id,
            quality=Quality.hd,
            import_status=ImportOutcome.imported,
        )
    )
    await db.commit()
    return user_id, movie_id, file_id, tmdb


def _client(user_id: uuid.UUID, tmdb: str, **user_data: object) -> MagicMock:
    client = MagicMock()
    client.__enter__.return_value = client
    client.list_users.return_value = [MagicMock(id=user_id.hex)]
    client.series_provider_ids.return_value = {}
    client.iter_user_items.return_value = [
        {
            "Id": f"item-{tmdb}",
            "Type": "Movie",
            "Name": "Viewing Sync Movie",
            "RunTimeTicks": 100_000 * 10_000,
            "ProviderIds": {"Tmdb": tmdb},
            "UserData": {"PlayCount": 1, "LastPlayedDate": _PLAYED, **user_data},
        }
    ]
    return client


async def _poll(db, client: MagicMock):
    with patch("miramedia.viewing_sync.service.JellyfinClient", return_value=client):
        metrics = await ViewingSyncService(db).poll_once()
        await db.commit()
    assert metrics is not None
    run = (
        await db.execute(
            select(ViewingSyncRun).order_by(ViewingSyncRun.started_at.desc()).limit(1)
        )
    ).scalar_one()
    assert run.error_redacted is None
    assert run.status == "success"
    return metrics


@pytest.fixture
def sync_config(monkeypatch):
    cfg = MiraMediaConfig().viewing_sync
    monkeypatch.setattr(cfg, "enabled", True)

    def configure(user_id: uuid.UUID, **values: bool) -> None:
        # The Jellyfin ID can have hyphens in the configuration.
        monkeypatch.setattr(cfg.jellyfin, "user_map", {str(user_id): str(user_id)})
        for key, value in values.items():
            monkeypatch.setattr(cfg, key, value)

    return configure


async def _state(db, user_id):
    progress = (
        await db.execute(
            select(PlaybackProgress)
            .where(PlaybackProgress.user_id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    watch = (
        await db.execute(
            select(MediaWatchState)
            .where(MediaWatchState.user_id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    return progress, watch


def test_proposals_only_then_apply_reads_the_plays_again(
    db, run_async, sync_config
) -> None:
    async def body() -> None:
        user_id, movie_id, file_id, tmdb = await _seed(db)
        client = _client(user_id, tmdb, Played=True)

        sync_config(user_id)
        metrics = await _poll(db, client)
        assert (metrics.proposed_watched_sets, metrics.applied) == (1, 0)
        assert await _state(db, user_id) == (None, None)

        # The option has its own cursor, so the old play is read and applied.
        sync_config(user_id, apply_watched=True)
        metrics = await _poll(db, client)
        assert client.iter_user_items.call_args.kwargs["min_last_played_date"] is None
        assert metrics.applied == 1
        progress, watch = await _state(db, user_id)
        assert progress.movie_file_id == file_id
        assert (progress.completed, progress.updated_at) == (True, _PLAYED_AT)
        assert (watch.movie_id, watch.watched) == (movie_id, True)
        assert (watch.source, watch.play_count) == ("derived", 1)
        assert watch.watched_at == _PLAYED_AT

        # A run that repeats the event changes nothing.
        metrics = await _poll(db, client)
        assert (
            client.iter_user_items.call_args.kwargs["min_last_played_date"]
            == _PLAYED_AT
        )
        assert (metrics.applied, metrics.skipped_no_op) == (0, 1)
        _, watch = await _state(db, user_id)
        assert watch.play_count == 1

        rows, _total = await ViewingSyncRepository(db).list_proposals(
            action=None, limit=50, offset=0
        )
        applied = next(row for row in rows if row.applied_at is not None)
        assert applied.title == "Viewing Sync Movie"
        assert applied.user_email == f"{user_id.hex}@test.local"

    run_async(body())


def test_apply_progress_keeps_newer_local_progress(db, run_async, sync_config) -> None:
    async def body() -> None:
        from miramedia.playback.repository import PlaybackRepository
        from miramedia.playback.schemas import MediaKind

        user_id, _movie_id, file_id, tmdb = await _seed(db)
        sync_config(user_id, apply_progress=True)
        ticks = 40_000 * 10_000
        metrics = await _poll(db, _client(user_id, tmdb, PlaybackPositionTicks=ticks))
        assert metrics.applied == 1
        progress, _ = await _state(db, user_id)
        assert (progress.position_ms, progress.completed) == (40_000, False)
        assert progress.updated_at == _PLAYED_AT

        await PlaybackRepository(db).upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=70_000,
            duration_ms=100_000,
            completed=False,
        )
        older = _client(
            user_id,
            tmdb,
            PlaybackPositionTicks=50_000 * 10_000,
            LastPlayedDate="2026-01-11T12:00:00Z",
        )
        metrics = await _poll(db, older)
        assert (metrics.applied, metrics.skipped_local_newer) == (0, 1)
        progress, _ = await _state(db, user_id)
        assert progress.position_ms == 70_000

    run_async(body())


def test_a_new_run_ends_an_interrupted_run(db, run_async) -> None:
    async def body() -> None:
        repo = ViewingSyncRepository(db)
        connector = uuid.uuid4().hex
        old = await repo.start_run(connector)
        old.started_at = datetime.now(UTC) - timedelta(hours=7)
        active = await repo.start_run(connector)
        await db.commit()
        await repo.start_run(connector)
        await db.commit()
        await db.refresh(old)
        await db.refresh(active)
        assert (old.status, old.error_redacted) == ("error", "The run was interrupted.")
        assert old.finished_at is not None
        assert active.status == "running"

    run_async(body())


def test_failed_write_keeps_the_cursor(db, run_async, sync_config) -> None:
    async def body() -> None:
        # The mapped user does not exist in MiraMedia.
        _user, _movie, _file, tmdb = await _seed(db)
        missing = uuid.uuid4()
        sync_config(missing, apply_watched=True)
        with patch(
            "miramedia.viewing_sync.service.JellyfinClient",
            return_value=_client(missing, tmdb, Played=True),
        ):
            metrics = await ViewingSyncService(db).poll_once()
            await db.commit()
        assert metrics is not None
        assert (metrics.applied, metrics.apply_errors) == (0, 1)
        cursors = await ViewingSyncRepository(db).get_user_cursors(
            "jellyfin+watched", [str(missing)]
        )
        assert cursors[str(missing)] is None
        proposals = (
            await db.execute(
                select(ViewingSyncProposal).where(
                    ViewingSyncProposal.miramedia_user_id == missing
                )
            )
        ).scalars()
        assert [row.applied_at for row in proposals] == [None]

    run_async(body())
