from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.sql import operators
from sqlalchemy.sql.selectable import Select

from miramedia.file_status import ImportOutcome
from miramedia.movies.models import Movie, MovieFile
from miramedia.prune.repository import PruneRepository, _stat_imported_paths
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.schemas import Quality


def test_candidate_freed_bytes_respects_hard_links(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    first = root / "first.mkv"
    first.write_bytes(b"media bytes")
    second = root / "second.mkv"
    second.hardlink_to(first)
    file_ids = (uuid4(), uuid4())
    sizes = _stat_imported_paths(
        file_ids, {file_ids[0]: first, file_ids[1]: second}, root
    )
    assert sizes == (2 * len(b"media bytes"), len(b"media bytes"))
    external = tmp_path / "external.mkv"
    external.hardlink_to(first)
    sizes = _stat_imported_paths(file_ids[:1], {file_ids[0]: first}, root)
    assert sizes == (len(b"media bytes"), 0)


def test_hardlinked_import_is_expiry_eligible_without_reclaimable_bytes(
    tmp_path: Path,
) -> None:
    from datetime import timedelta

    from miramedia.movies.schemas import MovieFile
    from miramedia.prune.config import PruneConfig
    from miramedia.prune.eligibility import PruneCandidate, UserWatch, plan_prune

    root = tmp_path / "library"
    root.mkdir()
    media_path = root / "movie.mkv"
    media_path.write_bytes(b"imported media")
    outside_link = tmp_path / "external.mkv"
    outside_link.hardlink_to(media_path)
    media_id = uuid4()
    imported_file = MovieFile(
        movie_id=media_id,
        quality=Quality.fullhd,
        torrent_id=None,
        import_status=ImportOutcome.imported,
    )
    assert imported_file.torrent_id is None
    logical_bytes, reclaimable_bytes = _stat_imported_paths(
        (imported_file.id,), {imported_file.id: media_path}, root
    )
    now = datetime.now(UTC)
    candidate = PruneCandidate(
        "movie",
        media_id,
        None,
        "Imported movie",
        "Default",
        str(root),
        logical_bytes,
        now - timedelta(days=90),
        None,
        (imported_file.id,),
        watches=(UserWatch(True, now - timedelta(days=60), 1),),
        reclaimable_bytes=reclaimable_bytes,
    )
    plan = plan_prune(
        [candidate],
        PruneConfig(
            enabled=True,
            apply=True,
            expiry_enabled=True,
            watched_days=30,
            grace_days=0,
        ),
        now,
        {str(root): 0},
    )

    assert plan.selected == (candidate,)
    assert plan.bytes_by_volume == {str(root): 0}
    assert outside_link.read_bytes() == b"imported media"


@dataclass
class _ScalarResult:
    rows: list

    def __iter__(self):
        return iter(self.rows)


@dataclass
class _ExecuteResult:
    rows: list

    def all(self) -> list:
        return self.rows

    def scalars(self) -> _ScalarResult:
        return _ScalarResult(self.rows)


@dataclass
class PruneEpisodeLoadSession:
    """DB-free session that answers prune episode candidate SELECTs."""

    imported: list[tuple[Episode, Season, Show, EpisodeFile]] = field(
        default_factory=list
    )
    user_id: UUID = field(default_factory=uuid4)
    transaction_active: bool = False

    def _entity_names(self, stmt: Select) -> set[str]:
        return {
            getattr(desc.get("entity"), "__name__", "")
            for desc in stmt.column_descriptions
        }

    def _episode_id_eq(self, stmt: Select) -> UUID | None:
        for criterion in stmt._where_criteria:
            left = getattr(criterion, "left", None)
            right = getattr(criterion, "right", None)
            if getattr(left, "key", None) != "id":
                continue
            table = getattr(left, "table", None)
            if getattr(table, "name", None) != "episode":
                continue
            if getattr(criterion, "operator", None) != operators.eq:
                continue
            return getattr(right, "value", None)
        return None

    def _show_ids_in(self, stmt: Select) -> set[UUID] | None:
        for criterion in stmt._where_criteria:
            left = getattr(criterion, "left", None)
            right = getattr(criterion, "right", None)
            if getattr(left, "key", None) != "id":
                continue
            table = getattr(left, "table", None)
            if getattr(table, "name", None) != "show":
                continue
            if getattr(criterion, "operator", None) != operators.in_op:
                continue
            values = getattr(right, "value", None)
            if values is None:
                return set()
            return set(values)
        return None

    def _imported_rows(self) -> list[tuple[Episode, Season, Show, EpisodeFile]]:
        return [
            row
            for row in self.imported
            if row[3].import_status == ImportOutcome.imported
        ]

    async def execute(self, stmt) -> _ExecuteResult:
        self.transaction_active = True
        if not isinstance(stmt, Select):
            return _ExecuteResult([])
        names = self._entity_names(stmt)
        if names == {"User"}:
            from miramedia.auth.db import User

            return _ExecuteResult([User(id=self.user_id, email="u@example.com")])
        if names == {"MediaWatchState"}:
            return _ExecuteResult([])
        if names >= {"Episode", "Season", "Show", "EpisodeFile"}:
            rows = self._imported_rows()
            episode_id = self._episode_id_eq(stmt)
            if episode_id is not None:
                rows = [row for row in rows if row[0].id == episode_id]
            return _ExecuteResult(rows)
        if len(stmt.column_descriptions) == 3 and self._show_ids_in(stmt) is not None:
            allowed = self._show_ids_in(stmt) or set()
            rows = [
                (show.id, season.number, episode.number)
                for episode, season, show, _file in self._imported_rows()
                if show.id in allowed
            ]
            return _ExecuteResult(rows)
        if names == {"WatchlistItem"}:
            return _ExecuteResult([])
        return _ExecuteResult([])


@dataclass
class PruneMixedLoadSession(PruneEpisodeLoadSession):
    """Movie rows plus optional episodes; tracks idle-in-transaction state."""

    movie_imported: list[tuple[Movie, MovieFile]] = field(default_factory=list)

    def _imported_movie_rows(self) -> list[tuple[Movie, MovieFile]]:
        return [
            (movie, file)
            for movie, file in self.movie_imported
            if file.import_status == ImportOutcome.imported
        ]

    async def execute(self, stmt) -> _ExecuteResult:
        self.transaction_active = True
        if not isinstance(stmt, Select):
            return _ExecuteResult([])
        names = self._entity_names(stmt)
        if names >= {"Movie", "MovieFile"}:
            return _ExecuteResult(self._imported_movie_rows())
        if "MovieFile" in names and "Movie" not in names:
            return _ExecuteResult([])
        if "EpisodeFile" in names and "PlaybackProgress" in names:
            return _ExecuteResult([])
        return await super().execute(stmt)


def _imported_movie_file() -> tuple[Movie, MovieFile]:
    movie_id = uuid4()
    movie = Movie(
        id=movie_id,
        external_id=f"ext-{movie_id}",
        metadata_provider="native",
        name="Imported Movie",
        overview="",
        library="Default",
        prune_exempt=False,
        skipped=False,
        downloaded=False,
    )
    movie_file = MovieFile(
        id=uuid4(),
        movie_id=movie_id,
        quality=Quality.fullhd,
        codec="",
        hdr=False,
        source="",
        variant="",
        extra="",
        attempt_count=0,
        import_status=ImportOutcome.imported,
        imported_at=datetime.now(UTC),
        torrent_id=None,
    )
    return movie, movie_file


def _show_episode_file(
    *,
    show_id: UUID | None = None,
    season_number: int,
    episode_number: int,
    import_status: ImportOutcome = ImportOutcome.imported,
) -> tuple[Episode, Season, Show, EpisodeFile]:
    show_id = show_id or uuid4()
    season_id = uuid4()
    episode_id = uuid4()
    show = Show(
        id=show_id,
        external_id=f"ext-{show_id}",
        metadata_provider="native",
        name="Test Show",
        overview="",
        library="Default",
        ended=False,
        skipped=False,
        wanted_episode_count=0,
        downloaded_episode_count=0,
        list_progress_status="none",
    )
    season = Season(id=season_id, show_id=show_id, number=season_number)
    episode = Episode(
        id=episode_id,
        season_id=season_id,
        number=episode_number,
        title=f"E{episode_number:02}",
        overview=None,
    )
    episode_file = EpisodeFile(
        id=uuid4(),
        episode_id=episode_id,
        quality=Quality.hd,
        codec="",
        hdr=False,
        source="",
        variant="",
        extra="",
        attempt_count=0,
        import_status=import_status,
        imported_at=datetime.now(UTC),
    )
    return episode, season, show, episode_file


@pytest.fixture
def episode_load_env(monkeypatch, tmp_path: Path):
    import miramedia.prune.repository as repo_mod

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
    return root


@pytest.fixture
def mixed_load_env(monkeypatch, tmp_path: Path):
    import miramedia.prune.repository as repo_mod

    root = tmp_path / "movies"
    root.mkdir()
    media = root / "movie.mkv"
    media.write_bytes(b"x" * 128)

    async def _resolve_movie(files, _movies, _layout):
        return {f.id: media for f in files}

    async def _release_noop(_db) -> None:
        return None

    monkeypatch.setattr(repo_mod, "release_session_before_external_io", _release_noop)
    monkeypatch.setattr(
        "miramedia.torrents.integrity.batch_resolve_movie_paths_async",
        _resolve_movie,
    )
    return root


async def _episode_candidates(
    session: PruneEpisodeLoadSession,
    *,
    media_id: UUID | None = None,
    config=None,
):
    repo = PruneRepository(session)
    return await repo.load_candidates(
        include_movies=False,
        include_episodes=True,
        media_id=media_id,
        config=config,
    )


async def _mixed_candidates(session: PruneMixedLoadSession, *, config=None):
    repo = PruneRepository(session)
    return await repo.load_candidates(
        include_movies=True,
        include_episodes=True,
        config=config,
    )


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_filtered_reload_does_not_mark_single_episode_as_latest() -> None:
    e01 = _show_episode_file(season_number=1, episode_number=1)
    e02 = _show_episode_file(show_id=e01[2].id, season_number=1, episode_number=2)
    session = PruneEpisodeLoadSession(imported=[e01, e02])
    full = await _episode_candidates(session)
    by_id = {c.media_id: c for c in full}
    assert by_id[e01[0].id].is_latest_episode is False
    assert by_id[e02[0].id].is_latest_episode is True

    filtered = await _episode_candidates(session, media_id=e01[0].id)
    assert len(filtered) == 1
    assert filtered[0].media_id == e01[0].id
    assert filtered[0].is_latest_episode is False


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_latest_episode_key_is_per_show() -> None:
    show_a = _show_episode_file(season_number=1, episode_number=1)
    show_a_e2 = _show_episode_file(
        show_id=show_a[2].id, season_number=1, episode_number=2
    )
    show_b = _show_episode_file(season_number=1, episode_number=5)
    session = PruneEpisodeLoadSession(imported=[show_a, show_a_e2, show_b])
    full = await _episode_candidates(session)
    latest_by_show = {
        c.show_id: c.is_latest_episode for c in full if c.is_latest_episode
    }
    assert len(latest_by_show) == 2
    assert latest_by_show[show_a[2].id] is True
    assert latest_by_show[show_b[2].id] is True


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_unimported_newer_episode_does_not_steal_latest_protection() -> None:
    e01 = _show_episode_file(season_number=1, episode_number=1)
    e02 = _show_episode_file(show_id=e01[2].id, season_number=1, episode_number=2)
    e03_pending = _show_episode_file(
        show_id=e01[2].id,
        season_number=1,
        episode_number=3,
        import_status=ImportOutcome.pending,
    )
    session = PruneEpisodeLoadSession(imported=[e01, e02, e03_pending])
    full = await _episode_candidates(session)
    by_id = {c.media_id: c for c in full}
    assert by_id[e02[0].id].is_latest_episode is True
    assert e03_pending[0].id not in by_id


_GATE_TIMEOUT_SECONDS = 5.0


def _show_library_config(root: Path):
    from miramedia.config import MiraMediaConfig

    config = MiraMediaConfig.load_isolated()
    config.misc.show_directory = root
    return config


def _movie_library_config(root: Path):
    from miramedia.config import MiraMediaConfig

    config = MiraMediaConfig.load_isolated()
    config.misc.movie_directory = root
    return config


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_load_candidates_returns_empty_without_sizing_offload(
    monkeypatch,
) -> None:
    import miramedia.prune.repository as repo_mod

    to_thread_calls = 0
    real_to_thread = asyncio.to_thread

    async def _counting_to_thread(func, /, *args, **kwargs):
        nonlocal to_thread_calls
        to_thread_calls += 1
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(repo_mod.asyncio, "to_thread", _counting_to_thread)
    released_after_empty = False

    async def _release(_db) -> None:
        nonlocal released_after_empty
        released_after_empty = True

    monkeypatch.setattr(repo_mod, "release_session_before_external_io", _release)

    session = PruneEpisodeLoadSession(imported=[])
    result = await _episode_candidates(session)
    assert result == []
    assert to_thread_calls == 0
    assert released_after_empty is False


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_load_candidates_sizes_multiple_candidates_in_order(
    episode_load_env,
) -> None:
    config = _show_library_config(episode_load_env)
    e01 = _show_episode_file(season_number=1, episode_number=1)
    e02 = _show_episode_file(show_id=e01[2].id, season_number=1, episode_number=2)
    session = PruneEpisodeLoadSession(imported=[e01, e02])
    full = await _episode_candidates(session, config=config)
    assert [c.media_id for c in full] == [e01[0].id, e02[0].id]
    assert all(c.size_bytes == 128 and c.reclaimable_bytes == 128 for c in full)


@pytest.mark.usefixtures("mixed_load_env")
@pytest.mark.anyio
async def test_load_candidates_offloads_sizing_after_session_release(
    monkeypatch,
    mixed_load_env,
) -> None:
    config = _movie_library_config(mixed_load_env)
    import miramedia.prune.repository as repo_mod
    from miramedia.prune.eligibility import PruneCandidate

    sizing_entered = threading.Event()
    barrier_release = threading.Event()
    real_stat = repo_mod._stat_imported_paths

    movie_row = _imported_movie_file()
    session = PruneMixedLoadSession(
        movie_imported=[movie_row],
        imported=[],
    )

    async def tracking_release(db) -> None:
        if isinstance(db, PruneMixedLoadSession):
            db.transaction_active = False

    def gated_stat(
        file_ids: tuple[UUID, ...],
        paths: dict[UUID, Path | None],
        root: Path,
    ):
        assert threading.current_thread() is not threading.main_thread()
        for value in paths.values():
            if value is not None:
                assert isinstance(value, Path)
        for fid in file_ids:
            assert isinstance(fid, UUID)
        sizing_entered.set()
        assert not session.transaction_active, (
            "transaction must be closed before sizing"
        )
        try:
            if not barrier_release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                msg = "test gate was not released"
                raise AssertionError(msg)
            return real_stat(file_ids, paths, root)
        finally:
            barrier_release.set()

    def assert_value_only_jobs(
        jobs: list[tuple[PruneCandidate, dict[UUID, Path | None]]],
    ) -> None:
        for candidate, paths in jobs:
            assert type(candidate) is PruneCandidate
            assert isinstance(paths, dict)

    real_size = repo_mod._size_path_job_candidates

    def sized_on_thread(
        jobs: list[tuple[PruneCandidate, dict[UUID, Path | None]]],
    ) -> list[PruneCandidate]:
        assert_value_only_jobs(jobs)
        assert threading.current_thread() is not threading.main_thread()
        return real_size(jobs)

    monkeypatch.setattr(
        repo_mod, "release_session_before_external_io", tracking_release
    )
    monkeypatch.setattr(repo_mod, "_stat_imported_paths", gated_stat)
    monkeypatch.setattr(repo_mod, "_size_path_job_candidates", sized_on_thread)

    heartbeat_ran = asyncio.Event()

    async def heartbeat() -> None:
        heartbeat_ran.set()

    load_task = asyncio.create_task(_mixed_candidates(session, config=config))
    hb_task = asyncio.create_task(heartbeat())
    try:
        assert await asyncio.to_thread(sizing_entered.wait, _GATE_TIMEOUT_SECONDS)
        await asyncio.wait_for(heartbeat_ran.wait(), timeout=_GATE_TIMEOUT_SECONDS)
        barrier_release.set()
        result = await load_task
    finally:
        barrier_release.set()
        if not hb_task.done():
            hb_task.cancel()

    assert result[0].kind == "movie"
    assert result[0].size_bytes == 128


@pytest.mark.usefixtures("episode_load_env")
@pytest.mark.anyio
async def test_load_candidates_cancel_during_blocked_sizing_makes_no_db_calls(
    monkeypatch,
    episode_load_env,
) -> None:
    config = _show_library_config(episode_load_env)
    import miramedia.prune.repository as repo_mod

    sizing_entered = threading.Event()
    barrier_release = threading.Event()
    cancelled = threading.Event()
    db_after_cancel: list[str] = []
    real_stat = repo_mod._stat_imported_paths

    async def tracking_release(_db) -> None:
        return None

    def gated_stat(
        file_ids: tuple[UUID, ...],
        paths: dict[UUID, Path | None],
        root: Path,
    ):
        sizing_entered.set()
        try:
            if not barrier_release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                msg = "test gate was not released"
                raise AssertionError(msg)
            return real_stat(file_ids, paths, root)
        finally:
            barrier_release.set()

    class _TrackingSession(PruneEpisodeLoadSession):
        async def execute(self, stmt):
            if cancelled.is_set():
                db_after_cancel.append("execute")
            return await super().execute(stmt)

    monkeypatch.setattr(
        repo_mod, "release_session_before_external_io", tracking_release
    )
    monkeypatch.setattr(repo_mod, "_stat_imported_paths", gated_stat)

    e01 = _show_episode_file(season_number=1, episode_number=1)
    session = _TrackingSession(imported=[e01])
    load_task = asyncio.create_task(_episode_candidates(session, config=config))
    try:
        assert await asyncio.to_thread(sizing_entered.wait, _GATE_TIMEOUT_SECONDS)
        load_task.cancel()
        cancelled.set()
        with pytest.raises(asyncio.CancelledError):
            await load_task
    finally:
        barrier_release.set()

    await asyncio.sleep(0)
    assert load_task.cancelled()
    assert not db_after_cancel
