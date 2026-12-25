import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from miramedia.config import MiraMediaConfig
from miramedia.prune.backends.native import PruneApplyError, _require_fresh_candidate
from miramedia.prune.config import PruneConfig
from miramedia.prune.eligibility import PruneCandidate, UserWatch
from miramedia.prune.router import enqueue_prune, list_prune_runs, preview_prune


def _candidate(**changes) -> PruneCandidate:
    now = datetime.now(UTC)
    values = {
        "kind": "movie",
        "media_id": uuid4(),
        "show_id": None,
        "title": "Title",
        "library": "Default",
        "volume_path": "/media",
        "size_bytes": 10,
        "imported_at": now - timedelta(days=200),
        "released_on": None,
        "file_ids": (uuid4(),),
        "watches": (UserWatch(True, now - timedelta(days=60), 2),),
    }
    values.update(changes)
    return PruneCandidate(**values)


def _config() -> MiraMediaConfig:
    return MiraMediaConfig(
        prune={
            "enabled": True,
            "apply": True,
            "watched_days": 30,
            "expiry_enabled": True,
            "grace_days": 0,
        }
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"prune_exempt": True},
        {"recently_playing": True},
        {"file_ids": (uuid4(),)},
    ],
)
def test_apply_rejects_stale_protection_or_file_identity(changes) -> None:
    preview = _candidate()
    with pytest.raises(RuntimeError):
        _require_fresh_candidate(
            preview, _candidate(**changes), _config(), datetime.now(UTC)
        )


def test_prune_routes_declare_least_privilege_token_scopes() -> None:
    assert preview_prune.token_scope == "ops:read"
    assert list_prune_runs.token_scope == "ops:read"
    assert enqueue_prune.token_scope == "library:write"


@pytest.mark.parametrize("enabled", [True, False])
def test_fresh_policy_blocks_when_apply_or_enabled_is_turned_off(
    monkeypatch, enabled: bool
) -> None:
    config = MiraMediaConfig()
    monkeypatch.setattr(
        config,
        "prune",
        PruneConfig(enabled=enabled, apply=False, watched_days=30, expiry_enabled=True),
    )
    candidate = _candidate()
    with pytest.raises(RuntimeError, match="disabled"):
        _require_fresh_candidate(candidate, candidate, config, datetime.now(UTC))


def test_space_trigger_keeps_pruning_until_target_free_space() -> None:
    gib = 1024**3
    config = MiraMediaConfig()
    config.prune = PruneConfig(
        enabled=True,
        apply=True,
        watched_days=30,
        space_enabled=True,
        min_free_gb=5,
        target_free_gb=10,
    )
    candidate = _candidate()
    assert _require_fresh_candidate(
        candidate, candidate, config, datetime.now(UTC), 6 * gib
    )
    with pytest.raises(RuntimeError):
        _require_fresh_candidate(
            _candidate(), _candidate(), config, datetime.now(UTC), 10 * gib
        )


def test_expiry_trigger_does_not_stop_at_space_target() -> None:
    config = MiraMediaConfig()
    config.prune = PruneConfig(
        enabled=True,
        apply=True,
        watched_days=30,
        expiry_enabled=True,
        space_enabled=True,
        min_free_gb=5,
        target_free_gb=10,
    )

    candidate = _candidate()
    assert _require_fresh_candidate(candidate, candidate, config, datetime.now(UTC))


@pytest.mark.anyio
async def test_episode_apply_accepts_fresh_reload_when_latest_context_preserved(
    monkeypatch, tmp_path
) -> None:
    from dataclasses import replace

    import miramedia.prune.repository as repo_mod
    from miramedia.prune.repository import PruneRepository
    from tests.test_prune_repository import (
        PruneEpisodeLoadSession,
        _show_episode_file,
    )

    root = tmp_path / "library"
    root.mkdir()
    media = root / "ep.mkv"
    media.write_bytes(b"x" * 128)

    async def _resolve(files, _episodes, _shows, _layout):
        return {f.id: media for f in files}

    async def _release_noop(_db) -> None:
        return None

    monkeypatch.setattr(repo_mod, "release_session_before_external_io", _release_noop)
    monkeypatch.setattr(
        "miramedia.torrents.integrity.batch_resolve_episode_paths_async",
        _resolve,
    )

    config = MiraMediaConfig(misc={"show_directory": str(root)})
    monkeypatch.setattr(
        config,
        "prune",
        PruneConfig(
            enabled=True,
            apply=True,
            watched_days=30,
            expiry_enabled=True,
            grace_days=0,
        ),
    )

    e01 = _show_episode_file(season_number=1, episode_number=1)
    e02 = _show_episode_file(show_id=e01[2].id, season_number=1, episode_number=2)
    session = PruneEpisodeLoadSession(imported=[e01, e02])
    repo = PruneRepository(session)
    full = await repo.load_candidates(
        include_movies=False, include_episodes=True, config=config
    )
    preview = next(c for c in full if c.media_id == e01[0].id)
    fresh = (
        await repo.load_candidates(
            include_movies=False,
            include_episodes=True,
            config=config,
            media_id=e01[0].id,
        )
    )[0]
    assert preview.is_latest_episode is False
    assert fresh.is_latest_episode is False
    now = datetime.now(UTC)
    watched = (UserWatch(True, now - timedelta(days=60), 1),)
    state = {
        "watches": watched,
        "size_bytes": 128,
        "reclaimable_bytes": 128,
        "imported_at": now - timedelta(days=90),
    }
    preview = replace(preview, **state)
    fresh = replace(fresh, **state)
    assert _require_fresh_candidate(preview, fresh, config, now)


def test_apply_rejects_title_previewed_before_grace_window_ends(monkeypatch) -> None:
    now = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
    imported_at = now - timedelta(days=36)
    preview = _candidate(imported_at=imported_at, watches=())
    config = MiraMediaConfig()
    monkeypatch.setattr(
        config,
        "prune",
        PruneConfig(
            enabled=True,
            apply=True,
            added_days=30,
            grace_days=7,
            expiry_enabled=True,
        ),
    )
    with pytest.raises(PruneApplyError):
        _require_fresh_candidate(preview, preview, config, now)

    due = now + timedelta(days=1)
    assert _require_fresh_candidate(preview, preview, config, due) is preview


@pytest.mark.anyio
async def test_apply_inside_grace_window_retains_file_bytes(
    monkeypatch, tmp_path
) -> None:
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.movies import service as movie_module
    from miramedia.movies.service import MovieService
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend

    now = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
    imported_at = now - timedelta(days=36)
    file_id = uuid4()
    media_id = uuid4()
    media_path = tmp_path / "title.mkv"
    payload = b"keep-me" * 32
    media_path.write_bytes(payload)

    preview = PruneCandidate(
        kind="movie",
        media_id=media_id,
        show_id=None,
        title="Title",
        library="Default",
        volume_path=str(tmp_path),
        size_bytes=len(payload),
        imported_at=imported_at,
        released_on=None,
        file_ids=(file_id,),
        watches=(),
        reclaimable_bytes=len(payload),
    )
    fresh = preview

    repository = type(
        "Repo",
        (),
        {
            "db": object(),
            "delete_movie_file": AsyncMock(),
            "update_movie_skipped": AsyncMock(),
        },
    )()
    movie_service = MovieService(repository, None, None, None)
    monkeypatch.setattr(
        movie_service, "get_movie_root_path", lambda **_kwargs: tmp_path
    )
    monkeypatch.setattr(
        movie_module, "movie_file_stem_candidates", lambda *_args: ["title"]
    )
    monkeypatch.setattr(
        movie_service,
        "get_movie_by_id",
        AsyncMock(return_value=type("M", (), {"id": media_id})()),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    config = MiraMediaConfig()
    monkeypatch.setattr(
        config,
        "prune",
        PruneConfig(
            enabled=True,
            apply=True,
            added_days=30,
            grace_days=7,
            expiry_enabled=True,
        ),
    )

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[fresh]),
    )
    monkeypatch.setattr(
        backends.native,
        "datetime",
        type("DT", (), {"now": staticmethod(lambda _tz=None: now)})(),
    )

    backend = NativePruneBackend(config)
    with pytest.raises(PruneApplyError):
        await backend.apply(preview)

    repository.delete_movie_file.assert_not_awaited()
    repository.update_movie_skipped.assert_not_awaited()
    assert media_path.read_bytes() == payload


def test_unknown_volume_space_probe_fails_closed() -> None:
    config = MiraMediaConfig()
    config.prune = PruneConfig(
        enabled=True,
        apply=True,
        watched_days=30,
        space_enabled=True,
        min_free_gb=5,
        target_free_gb=10,
    )

    with pytest.raises(RuntimeError):
        _require_fresh_candidate(
            _candidate(), _candidate(), config, datetime.now(UTC), None
        )


def _space_only_config() -> MiraMediaConfig:
    config = MiraMediaConfig()
    config.prune = PruneConfig(
        enabled=True,
        apply=True,
        watched_days=30,
        space_enabled=True,
        expiry_enabled=False,
        min_free_gb=5,
        target_free_gb=10,
    )
    return config


def _blocking_volume_probe(monkeypatch, *, free_bytes: int | None):
    import threading

    import miramedia.prune.backends.native as native

    probe_entered = threading.Event()
    probe_release = threading.Event()
    probe_thread_id: dict[str, int] = {}
    gib = 1024**3

    def fake_probe(_library: str, _volume_path: str):
        probe_thread_id["id"] = threading.get_ident()
        loop_thread = probe_thread_id.get("loop")
        assert loop_thread is not None
        assert probe_thread_id["id"] != loop_thread
        probe_entered.set()
        assert probe_release.wait(timeout=5.0)
        if free_bytes is None:
            return type("Volume", (), {"free_bytes": None})()
        return type("Volume", (), {"free_bytes": free_bytes * gib})()

    monkeypatch.setattr(native, "probe_volume", fake_probe)
    return probe_entered, probe_release, probe_thread_id


@pytest.mark.anyio
async def test_movie_apply_volume_probe_runs_off_event_loop(
    monkeypatch, tmp_path
) -> None:
    import threading
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend

    file_id = uuid4()
    media_id = uuid4()
    media_path = tmp_path / "title.mkv"
    media_path.write_bytes(b"x")

    preview = _candidate(
        media_id=media_id,
        file_ids=(file_id,),
        volume_path=str(tmp_path),
    )
    fresh = preview
    config = _space_only_config()
    probe_entered, probe_release, probe_thread_id = _blocking_volume_probe(
        monkeypatch, free_bytes=6
    )
    probe_thread_id["loop"] = threading.get_ident()
    delete_started = threading.Event()

    async def mark_delete(*_args, **_kwargs):
        delete_started.set()

    movie_service = SimpleNamespace(
        movie_repository=SimpleNamespace(db=object(), update_movie_skipped=AsyncMock()),
        get_movie_by_id=AsyncMock(return_value=SimpleNamespace(id=media_id)),
        delete_movie_file=AsyncMock(side_effect=mark_delete),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[fresh]),
    )

    backend = NativePruneBackend(config)
    loop_progress = threading.Event()

    async def run_apply() -> None:
        apply_task = asyncio.create_task(backend.apply(preview))
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)
            assert not delete_started.is_set()

            async def progress() -> None:
                loop_progress.set()

            progress_task = asyncio.create_task(progress())
            await asyncio.sleep(0)
            assert loop_progress.is_set()
            await progress_task

            probe_release.set()
            await apply_task
        finally:
            probe_release.set()

    await run_apply()
    assert delete_started.is_set()
    movie_service.delete_movie_file.assert_awaited()


@pytest.mark.anyio
async def test_episode_apply_volume_probe_runs_off_event_loop(
    monkeypatch, tmp_path
) -> None:
    import threading
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend

    file_id = uuid4()
    media_id = uuid4()
    show_id = uuid4()
    media_path = tmp_path / "ep.mkv"
    media_path.write_bytes(b"x")

    preview = _candidate(
        kind="episode",
        media_id=media_id,
        show_id=show_id,
        file_ids=(file_id,),
        volume_path=str(tmp_path),
    )
    fresh = preview
    config = _space_only_config()
    probe_entered, probe_release, probe_thread_id = _blocking_volume_probe(
        monkeypatch, free_bytes=6
    )
    probe_thread_id["loop"] = threading.get_ident()
    delete_started = threading.Event()

    async def mark_delete(*_args, **_kwargs):
        delete_started.set()

    show_service = SimpleNamespace(
        show_repository=SimpleNamespace(
            db=object(), update_episode_skipped=AsyncMock()
        ),
        delete_episode_file=AsyncMock(side_effect=mark_delete),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def show_context():
        yield show_service

    monkeypatch.setattr(backends.native, "bg_show_service", show_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[fresh]),
    )

    backend = NativePruneBackend(config)

    async def run_apply() -> None:
        apply_task = asyncio.create_task(backend.apply(preview))
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)
            assert not delete_started.is_set()
            probe_release.set()
            await apply_task
        finally:
            probe_release.set()

    await run_apply()
    assert delete_started.is_set()
    show_service.delete_episode_file.assert_awaited()


@pytest.mark.anyio
async def test_space_apply_volume_probe_unknown_free_space_skips_delete(
    monkeypatch, tmp_path
) -> None:
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.movies.service import MovieService
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend, PruneApplyError

    file_id = uuid4()
    media_id = uuid4()
    preview = _candidate(
        media_id=media_id, file_ids=(file_id,), volume_path=str(tmp_path)
    )
    config = _space_only_config()
    import miramedia.prune.backends.native as native

    monkeypatch.setattr(
        native,
        "probe_volume",
        lambda *_args: type("Volume", (), {"free_bytes": None})(),
    )

    repository = type(
        "Repo",
        (),
        {
            "db": object(),
            "delete_movie_file": AsyncMock(),
            "update_movie_skipped": AsyncMock(),
        },
    )()
    movie_service = MovieService(repository, None, None, None)
    monkeypatch.setattr(
        movie_service,
        "get_movie_by_id",
        AsyncMock(return_value=type("M", (), {"id": media_id})()),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[preview]),
    )

    backend = NativePruneBackend(config)
    with pytest.raises(PruneApplyError):
        await backend.apply(preview)
    repository.delete_movie_file.assert_not_awaited()


@pytest.mark.anyio
async def test_space_apply_volume_probe_at_target_skips_delete(
    monkeypatch, tmp_path
) -> None:
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.movies.service import MovieService
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend, PruneApplyError

    file_id = uuid4()
    media_id = uuid4()
    preview = _candidate(
        media_id=media_id, file_ids=(file_id,), volume_path=str(tmp_path)
    )
    config = _space_only_config()
    import miramedia.prune.backends.native as native

    gib = 1024**3
    monkeypatch.setattr(
        native,
        "probe_volume",
        lambda *_args: type("Volume", (), {"free_bytes": 10 * gib})(),
    )

    repository = type(
        "Repo",
        (),
        {
            "db": object(),
            "delete_movie_file": AsyncMock(),
            "update_movie_skipped": AsyncMock(),
        },
    )()
    movie_service = MovieService(repository, None, None, None)
    monkeypatch.setattr(
        movie_service,
        "get_movie_by_id",
        AsyncMock(return_value=type("M", (), {"id": media_id})()),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[preview]),
    )

    backend = NativePruneBackend(config)
    with pytest.raises(PruneApplyError):
        await backend.apply(preview)
    repository.delete_movie_file.assert_not_awaited()


@pytest.mark.anyio
async def test_space_apply_volume_probe_exempt_before_reload_skips_delete(
    monkeypatch, tmp_path
) -> None:
    import threading
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend, PruneApplyError

    file_id = uuid4()
    media_id = uuid4()
    media_path = tmp_path / "title.mkv"
    media_path.write_bytes(b"x")
    preview = _candidate(
        media_id=media_id, file_ids=(file_id,), volume_path=str(tmp_path)
    )
    config = _space_only_config()
    probe_entered, probe_release, probe_thread_id = _blocking_volume_probe(
        monkeypatch, free_bytes=6
    )
    probe_thread_id["loop"] = threading.get_ident()
    reload_rows = [preview]
    session_open = threading.Event()

    movie_service = SimpleNamespace(
        movie_repository=SimpleNamespace(db=object(), update_movie_skipped=AsyncMock()),
        get_movie_by_id=AsyncMock(return_value=SimpleNamespace(id=media_id)),
        delete_movie_file=AsyncMock(),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        session_open.set()
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(side_effect=lambda *_a, **_k: reload_rows),
    )

    backend = NativePruneBackend(config)

    async def run_apply() -> None:
        apply_task = asyncio.create_task(backend.apply(preview))
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)
            assert not session_open.is_set()
            reload_rows[0] = replace(preview, prune_exempt=True)
            probe_release.set()
            with pytest.raises(PruneApplyError):
                await apply_task
        finally:
            probe_release.set()

    await run_apply()
    movie_service.delete_movie_file.assert_not_awaited()
    assert media_path.exists()


@pytest.mark.anyio
async def test_space_apply_volume_probe_include_movies_off_before_reload_skips_delete(
    monkeypatch, tmp_path
) -> None:
    import threading
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend, PruneApplyError

    file_id = uuid4()
    media_id = uuid4()
    media_path = tmp_path / "title.mkv"
    media_path.write_bytes(b"x")
    preview = _candidate(
        media_id=media_id, file_ids=(file_id,), volume_path=str(tmp_path)
    )
    config = _space_only_config()
    probe_entered, probe_release, probe_thread_id = _blocking_volume_probe(
        monkeypatch, free_bytes=6
    )
    probe_thread_id["loop"] = threading.get_ident()
    session_open = threading.Event()

    movie_service = SimpleNamespace(
        movie_repository=SimpleNamespace(db=object(), update_movie_skipped=AsyncMock()),
        get_movie_by_id=AsyncMock(return_value=SimpleNamespace(id=media_id)),
        delete_movie_file=AsyncMock(),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        session_open.set()
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[preview]),
    )

    backend = NativePruneBackend(config)

    async def run_apply() -> None:
        apply_task = asyncio.create_task(backend.apply(preview))
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)
            assert not session_open.is_set()
            config.prune = PruneConfig(
                enabled=True,
                apply=True,
                watched_days=30,
                space_enabled=True,
                expiry_enabled=False,
                min_free_gb=5,
                target_free_gb=10,
                include_movies=False,
            )
            probe_release.set()
            with pytest.raises(PruneApplyError):
                await apply_task
        finally:
            probe_release.set()

    await run_apply()
    movie_service.delete_movie_file.assert_not_awaited()
    assert media_path.exists()


@pytest.mark.anyio
async def test_space_apply_volume_probe_cancel_before_delete_skips_delete(
    monkeypatch, tmp_path
) -> None:
    import threading
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from miramedia import database
    from miramedia.movies.service import MovieService
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend

    file_id = uuid4()
    media_id = uuid4()
    preview = _candidate(
        media_id=media_id, file_ids=(file_id,), volume_path=str(tmp_path)
    )
    config = _space_only_config()
    probe_entered, probe_release, probe_thread_id = _blocking_volume_probe(
        monkeypatch, free_bytes=6
    )
    probe_thread_id["loop"] = threading.get_ident()

    repository = type(
        "Repo",
        (),
        {
            "db": object(),
            "delete_movie_file": AsyncMock(),
            "update_movie_skipped": AsyncMock(),
        },
    )()
    movie_service = MovieService(repository, None, None, None)
    monkeypatch.setattr(
        movie_service,
        "get_movie_by_id",
        AsyncMock(return_value=type("M", (), {"id": media_id})()),
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[preview]),
    )

    backend = NativePruneBackend(config)

    async def run_apply() -> None:
        apply_task = asyncio.create_task(backend.apply(preview))
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)
            apply_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await apply_task
        finally:
            probe_release.set()

    await run_apply()
    repository.delete_movie_file.assert_not_awaited()
