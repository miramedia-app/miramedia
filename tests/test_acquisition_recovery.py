"""No live client or database. Model the boundary where an add loses its reply."""

from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.exceptions import ConflictError, DownloadClientUnavailableError
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.repository import MovieRepository
from miramedia.shows.repository import ShowRepository
from miramedia.torrents.recovery import (
    AcquisitionOutcomeUnknownError,
    build_attempt,
    check_review,
    reconcile_attempt,
    transition_statement,
)
from miramedia.torrents.schemas import MediaType, TorrentStatus
from tests.fakes import build_movie_service
from tests.fakes.repositories import make_movie
from tests.test_reused_download_cleanup import _build_harness, _indexer_result

NOW = datetime(2026, 12, 26, tzinfo=UTC)


def test_expired_review_and_changed_selection_need_a_new_decision() -> None:
    principal = uuid4()
    result = _indexer_result("Sintel.2010.1080p")
    attempt = build_attempt(
        result=result,
        principal_id=principal,
        media_type=MediaType.movie,
        media_id=uuid4(),
        client_key="demo",
        payload_key="a" * 40,
        now=NOW,
    )
    check_review(attempt, attempt, now=NOW)
    with pytest.raises(ConflictError):
        check_review(attempt, attempt, now=NOW + timedelta(minutes=6))
    for key, value in (
        ("principal_id", uuid4()),
        ("media_id", uuid4()),
        ("result_id", uuid4()),
        ("source_revision", "changed"),
        ("client_key", "other"),
        ("payload_key", "b" * 40),
        ("action", "retry_import"),
        ("scope", {"episode_target": [1, 3]}),
    ):
        changed = build_attempt(
            result=result,
            principal_id=principal,
            media_type=MediaType.movie,
            media_id=attempt.media_id,
            client_key="demo",
            payload_key="a" * 40,
            now=NOW,
        )
        setattr(changed, key, value)
        with pytest.raises(ConflictError):
            check_review(attempt, changed, now=NOW)
    sql = str(
        transition_statement(attempt, "dispatched").compile(
            dialect=postgresql.dialect()
        )
    )
    assert "state =" in sql
    assert "expires_at > clock_timestamp()" in sql
    assert "revision =" in sql


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["auth_log_in", "torrents_info", "torrents_add"])
async def test_client_outage_allows_retry_only_before_add(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    from tests.test_qbittorrent_category import StatefulFakeQbittorrentApi, _make_client

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    result = _indexer_result("Sintel.2010.1080p")
    api = StatefulFakeQbittorrentApi()
    backend = _make_client(api)

    def unavailable(**_kwargs):
        raise TimeoutError

    async def submit():
        return await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )

    uncertain = stage == "torrents_add"
    with monkeypatch.context() as context:
        context.setattr(h.client, "download", backend.download_torrent)
        context.setattr(api, stage, unavailable)
        error = (
            AcquisitionOutcomeUnknownError
            if uncertain
            else DownloadClientUnavailableError
        )
        with pytest.raises(error):
            await submit()
    attempt = next(iter(h.torrent_repo.acquisitions.rows.values()))
    if uncertain:
        assert attempt.state == "outcome_unknown"
        with pytest.raises(AcquisitionOutcomeUnknownError):
            await submit()
        assert not h.client.payloads
    else:
        assert attempt.state == "rejected"
        monkeypatch.setattr(h.service, "_spawn_post_add_verifier", lambda _t: None)
        await submit()
        assert len(h.movie_repo.movie_files) == 1


def test_native_folder_error_is_a_definite_failure(monkeypatch, tmp_path) -> None:
    from miramedia.torrents.backends.native import NativeDownloadClient
    from miramedia.torrents.recovery import ClientRejectedError

    folder = tmp_path / "occupied"
    folder.touch()
    backend = object.__new__(NativeDownloadClient)
    monkeypatch.setattr(backend, "_resolve_paths", lambda _title: (folder, folder))
    with pytest.raises(ClientRejectedError):
        backend.download_torrent(_indexer_result("Sintel.2010.1080p"))


@pytest.mark.anyio
async def test_accepted_add_lost_reply_no_second_candidate_then_exact_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _build_harness()
    movie = make_movie(name="Sintel")
    harness.movie_repo.add_movie(movie)
    service, _, _ = build_movie_service()
    result = _indexer_result("Sintel.2010.1080p")
    other = _indexer_result("Sintel.2010.720p")
    sent: list[str] = []

    def accept_then_timeout(release: IndexerQueryResult):
        sent.append(release.title)
        harness.client.download_torrent(release)
        raise TimeoutError

    monkeypatch.setattr(harness.client, "download", accept_then_timeout)
    monkeypatch.setattr(harness.service, "_spawn_post_add_verifier", lambda _t: None)

    async def download(item: IndexerQueryResult):
        return await harness.service.download_and_link(
            item,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, harness.movie_repo),
        )

    with pytest.raises(AcquisitionOutcomeUnknownError):
        await service._download_first_valid([result, other], "movie", download)
    with pytest.raises(AcquisitionOutcomeUnknownError):
        await download(other)
    assert sent == [result.title]
    assert not harness.client.removed_hashes
    assert not harness.movie_repo.movie_files
    row = next(iter(harness.torrent_repo.acquisitions.rows.values()))
    assert row.state == "outcome_unknown"
    payload = harness.client.payloads.pop("a" * 40)

    async def recover():
        return await reconcile_attempt(
            row,
            result,
            service=harness.service,
            movie_repository=cast(MovieRepository, harness.movie_repo),
            show_repository=cast(ShowRepository, harness.show_repo),
        )

    assert not await recover()
    assert row.state == "outcome_unknown"
    payload.torrent.status = TorrentStatus.paused
    harness.client.payloads["a" * 40] = payload
    assert await recover()
    assert row.state == "confirmed"
    assert not await recover()
    assert len(harness.movie_repo.movie_files) == 1
    assert payload.torrent.status == TorrentStatus.paused
    assert not harness.client.removed_hashes
    assert sent == [result.title]


@pytest.mark.anyio
async def test_reconciliation_keeps_preexisting_job_when_block_races(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _build_harness()
    movie = make_movie(name="Demo")
    h.movie_repo.add_movie(movie)
    result = _indexer_result("Demo.1080p")

    def lost(item: IndexerQueryResult):
        h.client.download_torrent(item)
        raise ConnectionError

    monkeypatch.setattr(h.client, "download", lost)
    with pytest.raises(AcquisitionOutcomeUnknownError):
        await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )
    h.torrent_repo.blocked_hashes.add("a" * 40)
    row = next(iter(h.torrent_repo.acquisitions.rows.values()))
    assert not await reconcile_attempt(
        row,
        result,
        service=h.service,
        show_repository=cast(ShowRepository, h.show_repo),
        movie_repository=cast(MovieRepository, h.movie_repo),
    )
    assert "a" * 40 in h.client.payloads
    assert not h.client.removed_hashes
    assert not h.movie_repo.movie_files
    assert "a" * 40 in h.torrent_repo.blocked_hashes


def test_read_only_preview_storage_and_identity(tmp_path) -> None:
    from miramedia.torrents.recovery_review import inspect_copy

    folder = tmp_path / "Sintel"
    destination = tmp_path / "library"
    folder.mkdir()
    destination.mkdir()
    path = folder / "Sintel.2010.mkv"
    path.touch()
    assert inspect_copy(folder, destination).action == "check_storage"
    with path.open("wb") as stream:
        stream.truncate(200_000_000)
    first = inspect_copy(folder, destination)
    assert first.action == "retry_import"
    assert path.stat().st_size == 200_000_000
    with path.open("r+b") as stream:
        stream.write(b"demo")
    assert first.revision != inspect_copy(folder, destination).revision
    with path.open("r+b") as stream:
        stream.write(b"\x7fELF")
    assert inspect_copy(folder, destination).action == "find_another_release"
    assert inspect_copy(folder, tmp_path / "missing").action == "check_storage"
    path.unlink()
    path.symlink_to(tmp_path / "missing")
    assert inspect_copy(folder, destination).action != "retry_import"


@pytest.mark.anyio
async def test_unapproved_title_cannot_skip_the_review_or_send_an_add() -> None:
    h = _build_harness()
    movie = make_movie(name="Sintel")
    h.movie_repo.add_movie(movie)
    result = _indexer_result("Sintel.2010.setup.exe")
    actor = uuid4()
    with pytest.raises(ConflictError):
        await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
            principal_id=actor,
            title_override_by=actor,
        )
    assert not h.client.payloads


@pytest.mark.anyio
async def test_missing_media_cannot_start_an_add() -> None:
    from miramedia.exceptions import NotFoundError

    h = _build_harness()
    with pytest.raises(NotFoundError):
        await h.service.download_and_link(
            _indexer_result("Gone.2010"),
            MediaType.movie,
            uuid4(),
            movie_repository=cast(MovieRepository, h.movie_repo),
        )
    assert not h.client.payloads
    assert not h.torrent_repo.acquisitions.rows


@pytest.mark.anyio
async def test_title_review_is_one_use_and_bound_to_the_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.torrents.recovery_review import prepare_title_review
    from miramedia.torrents.schemas import UnifiedDownloadRequest

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    result = _indexer_result("Sintel.2010.setup.exe")
    actor = uuid4()
    body = UnifiedDownloadRequest(
        media_type=MediaType.movie, media_id=movie.id, indexer_result_id=result.id
    )
    review = await prepare_title_review(body, result, actor, h.service)
    monkeypatch.setattr(h.service, "_spawn_post_add_verifier", lambda _t: None)

    async def submit(user, variant=""):
        return await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
            principal_id=user,
            title_override_by=user,
            variant=variant,
            review_id=review.review_id,
        )

    with pytest.raises(ConflictError):
        await submit(uuid4())
    with pytest.raises(ConflictError):
        await submit(actor, "different")
    assert not h.client.payloads
    torrent = await submit(actor)
    assert torrent.id in h.torrent_repo.torrents
    with pytest.raises(ConflictError):
        await submit(actor)
    assert len(h.movie_repo.movie_files) == 1


@pytest.mark.anyio
async def test_crash_after_link_and_duplicate_scheduler_trigger_never_add_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    result = _indexer_result("Sintel.2010.1080p")
    add = h.client.download
    adds = []

    def counted(item):
        adds.append(item.id)
        return add(item)

    monkeypatch.setattr(h.client, "download", counted)
    monkeypatch.setattr(h.service, "_spawn_post_add_verifier", lambda _: None)
    ledger = h.torrent_repo.acquisitions
    advance = ledger.advance

    async def crash_on_confirm(item, state, **kwargs):
        if state == "confirmed":
            raise RuntimeError
        await advance(item, state, **kwargs)

    monkeypatch.setattr(ledger, "advance", crash_on_confirm)
    with pytest.raises(AcquisitionOutcomeUnknownError):
        await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )
    assert len(h.movie_repo.movie_files) == 1
    row = next(iter(ledger.rows.values()))
    assert row.state == "dispatched"
    monkeypatch.setattr(ledger, "advance", advance)
    assert await reconcile_attempt(
        row,
        result,
        service=h.service,
        movie_repository=cast(MovieRepository, h.movie_repo),
        show_repository=cast(ShowRepository, h.show_repo),
    )
    assert row.state == "confirmed"
    # A second feed sees the same hash with a fresh result ID.
    service, _, _ = build_movie_service()

    async def download(item):
        return await h.service.download_and_link(
            item,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )

    second = _indexer_result(result.title)
    assert (
        await service._download_first_valid(
            [second, _indexer_result("Other")], "movie", download
        )
        is second
    )
    assert next(iter(h.movie_repo.movie_files.values())).torrent_id == row.torrent_id
    assert len(h.movie_repo.movie_files) == 1
    assert adds == [result.id]
    assert not h.client.removed_hashes


@pytest.mark.anyio
async def test_cleanup_timeout_keeps_the_pending_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))

    async def fail_link(**_):
        msg = "duplicate"
        raise ConflictError(msg)

    def timeout(*_):
        raise TimeoutError

    monkeypatch.setattr(h.movie_repo, "add_movie_file", fail_link)
    monkeypatch.setattr(h.client, "remove_torrent", timeout)
    with pytest.raises(AcquisitionOutcomeUnknownError):
        await h.service.download_and_link(
            _indexer_result("Sintel.2010"),
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )
    row = next(iter(h.torrent_repo.acquisitions.rows.values()))
    assert row.state == "outcome_unknown"
    assert row.operation_key
    assert h.client.payloads
    assert not h.client.removed_hashes


def test_payload_is_pinned_between_preflight_and_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.torrents import inspection

    result = _indexer_result("Sintel.2010")
    result.download_url = "https://example.invalid/file.torrent"
    responses = iter(f"magnet:?xt=urn:btih:{letter * 40}" for letter in ("a", "b"))
    monkeypatch.setattr(
        inspection, "_guarded_fetch_torrent", lambda *_args, **_kw: next(responses)
    )
    first = inspection.inspect_torrent(result)
    assert first.info_hash == "a" * 40
    assert inspection.load_torrent(result).info_hash == first.info_hash


@pytest.mark.anyio
async def test_routes_repeat_the_disk_checks_and_consume_one_review(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from miramedia.auth.db import User
    from miramedia.movies.schemas import MovieFile
    from miramedia.torrents import recovery_review, router
    from miramedia.torrents.recovery_review import (
        RecoveryExecution,
        RecoveryReviewRequest,
        RecoveryTarget,
    )
    from miramedia.torrents.schemas import Quality, Torrent
    from tests.fakes import build_show_service

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    movies, _, _ = build_movie_service(h.movie_repo)
    shows, _, _ = build_show_service(h.show_repo)
    actor = User(id=uuid4(), is_superuser=True, is_active=True)
    job = Torrent(
        title="Sintel",
        quality=Quality.fullhd,
        status=TorrentStatus.finished,
        hash="a" * 40,
    )
    link = MovieFile(movie_id=movie.id, quality=job.quality, torrent_id=job.id)
    h.movie_repo.movie_files[link.id] = link
    folder = tmp_path / "source"
    folder.mkdir()
    file = folder / "Sintel.mkv"
    with file.open("wb") as data:
        data.truncate(200_000_000)
    parent = tmp_path / "library"
    parent.mkdir()
    monkeypatch.setattr(movies, "_movie_library_parent", lambda _media: parent)
    monkeypatch.setattr(
        movies, "get_movie_root_path", lambda _media, **_options: parent / "Sintel"
    )
    monkeypatch.setattr(
        recovery_review, "completed_dir_for_title", lambda _title: folder
    )

    async def scalar(stmt):
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        if "FROM acquisition_attempt" in sql:
            return None
        assert "JOIN movie_file" in sql
        return job

    async def import_movie(_service, torrent, *_services):
        assert torrent.id == link.torrent_id
        link.attempt_count += 1

    monkeypatch.setattr(h.torrent_repo.db, "scalar", scalar, raising=False)
    monkeypatch.setattr(router, "retry_torrent_import", import_movie)
    target = RecoveryTarget(context="movie", media_id=movie.id)

    async def inspect():
        return await router.preview_recovery(target, actor, h.service, movies, shows)

    async def review():
        decision = await inspect()
        assert decision.revision
        approval = await router.review_recovery(
            RecoveryReviewRequest(target=target, revision=decision.revision),
            actor,
            h.service,
            movies,
            shows,
        )
        return RecoveryExecution(target=target, review_id=approval.review_id)

    assert (await inspect()).action == "retry_import"
    assert not h.torrent_repo.acquisitions.rows
    assert link.attempt_count == 0
    first = await review()
    with file.open("r+b") as data:
        data.write(b"changed source")
    with pytest.raises(ConflictError):
        await router.execute_recovery(first, actor, h.service, movies, shows)
    second = await review()
    other = User(id=uuid4(), is_superuser=True, is_active=True)
    with pytest.raises(ConflictError):
        await router.execute_recovery(second, other, h.service, movies, shows)
    parent.rmdir()
    assert (await inspect()).action == "check_storage"
    with pytest.raises(ConflictError):
        await router.execute_recovery(second, actor, h.service, movies, shows)
    parent.mkdir()
    latest = await review()
    assert link.attempt_count == 0
    await router.execute_recovery(latest, actor, h.service, movies, shows)
    with pytest.raises(ConflictError):
        await router.execute_recovery(latest, actor, h.service, movies, shows)
    assert link.attempt_count == 1
    h.torrent_repo.blocked_hashes.add(job.hash)
    assert (await inspect()).action == "find_another_release"
    assert h.torrent_repo.blocked_hashes == {job.hash}
    assert not h.client.payloads
    assert not h.client.removed_hashes


def test_changed_nzb_upload_needs_a_new_review_even_with_the_same_title() -> None:
    from miramedia.torrents.parsing import usenet_release_key
    from miramedia.torrents.recovery import source_revision

    original = _indexer_result("Sintel.2010", usenet=True).model_copy(
        update={"nzb": b"synthetic original"}
    )
    changed = original.model_copy(update={"nzb": b"synthetic replacement"})
    actor, movie = uuid4(), uuid4()

    def build(item: IndexerQueryResult):
        return build_attempt(
            result=item,
            principal_id=actor,
            media_type=MediaType.movie,
            media_id=movie,
            client_key="demo",
            payload_key=usenet_release_key(item.title, item.size),
            now=NOW,
        )

    attempted = build(original)
    assert attempted.job_id is None
    assert b"synthetic original" not in str(attempted.scope).encode()
    with pytest.raises(ConflictError):
        check_review(attempted, build(changed), now=NOW)
    # Once the client supplies a job ID, polling it only needs the safe result fields.
    assert (
        source_revision(original.model_copy(update={"nzb": None}))
        == attempted.source_revision
    )


def _sql(statement):
    return str(
        statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


@pytest.mark.parametrize("action", ["retry_import", "check_client"])
def test_abandoned_reviews_expire_without_replay_and_late_workers_are_fenced(
    action: str,
) -> None:
    from miramedia.torrents.recovery import (
        reclaim_reviews_statement,
        renew_review_statement,
    )

    item = build_attempt(
        result=_indexer_result("Sintel"),
        principal_id=uuid4(),
        media_type=MediaType.movie,
        media_id=uuid4(),
        client_key="library",
        payload_key="a" * 40,
        now=NOW,
    )
    item.state = "dispatched"
    item.revision = 7
    item.action = action
    item.operation_key = f"{action}:{uuid4()}"
    sweep = _sql(reclaim_reviews_statement())
    assert "IN ('retry_import', 'check_client')" in sweep
    assert "'add'" not in sweep
    assert "state='expired'" in sweep
    assert "operation_key=NULL" in sweep
    assert "updated_at <= clock_timestamp()" in sweep
    assert "FOR UPDATE SKIP LOCKED" in sweep
    for field in ("id", "revision", "operation_key", "action", "updated_at"):
        assert f"acquisition_attempt.{field} = stale_reviews.{field}" in sweep
    for write in (
        renew_review_statement(item),
        transition_statement(item, "confirmed"),
    ):
        sql = _sql(write)
        assert "updated_at > clock_timestamp()" in sql
        assert "revision = 7" in sql
        assert str(item.id) in sql
        assert item.operation_key in sql
    item.state = "expired"
    with pytest.raises(ConflictError):
        transition_statement(item, "confirmed")


def test_single_episode_or_season_cannot_approve_sibling_episodes() -> None:
    from miramedia.torrents.recovery_review import RecoveryTarget, matches_pending_scope

    show = uuid4()
    item = build_attempt(
        result=_indexer_result("Demo.S01E01-E02"),
        principal_id=uuid4(),
        media_type=MediaType.show,
        media_id=show,
        client_key="client",
        payload_key="a" * 40,
    )
    first = RecoveryTarget(
        context="show", media_id=show, season_number=1, episode_number=1
    )
    season = first.model_copy(update={"episode_number": None})
    assert not matches_pending_scope(first, item)
    assert not matches_pending_scope(season, item)
    item.scope["episodes"] = [1]
    assert matches_pending_scope(first, item)
    item.scope["episodes"] = []
    assert matches_pending_scope(season, item)
    assert not matches_pending_scope(first, item)
    item.scope["seasons"] = [1, 2]
    assert not matches_pending_scope(season, item)
    item.scope["episode_target"] = [0, 3]
    assert not matches_pending_scope(first, item)
    assert matches_pending_scope(
        first.model_copy(update={"season_number": 0, "episode_number": 3}), item
    )


@pytest.mark.anyio
async def test_new_search_id_does_not_repeat_an_identical_sabnzbd_add() -> None:
    from miramedia.torrents.recovery import (
        AcquisitionAlreadyLinkedError,
        source_revision,
    )

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    first = _indexer_result("Sintel.2010.1080p", usenet=True)
    second = _indexer_result(first.title, usenet=True)

    async def submit(item):
        return await h.service.download_and_link(
            item,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )

    assert first.id != second.id
    await submit(first)
    with pytest.raises(AcquisitionAlreadyLinkedError):
        await submit(second)
    assert list(h.client.payloads) == ["nzo-0"]
    assert len(h.movie_repo.movie_files) == 1
    # Matching a title and size cannot identify a different source.
    other = second.model_copy(
        update={"download_url": "https://example.invalid/other.nzb"}
    )
    assert source_revision(first) != source_revision(other)


@pytest.mark.anyio
@pytest.mark.parametrize("reused", [False, True])
async def test_orphan_sweep_rechecks_job_identity_after_an_upsert_with_a_lost_reply(
    monkeypatch: pytest.MonkeyPatch, reused: bool
) -> None:
    from miramedia.torrents.repository import TorrentRepository

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    result = _indexer_result("Sintel.2010.1080p")
    if reused:
        h.client.download_torrent(result)
    save = h.torrent_repo.save_torrent_outcome

    async def save_then_fail(*args, **kwargs):
        await save(*args, **kwargs)
        raise ConnectionError

    monkeypatch.setattr(h.torrent_repo, "save_torrent_outcome", save_then_fail)
    with pytest.raises(AcquisitionOutcomeUnknownError):
        await h.service.download_and_link(
            result,
            MediaType.movie,
            movie.id,
            movie_repository=cast(MovieRepository, h.movie_repo),
        )
    saved = next(iter(h.torrent_repo.torrents.values()))
    pending = next(iter(h.torrent_repo.acquisitions.rows.values()))
    assert pending.state == "outcome_unknown"
    assert pending.torrent_id is None
    assert pending.job_id == saved.hash
    if reused:
        # The first two checks let reconciliation adopt the job. Block it
        # just as the service is about to accept that recovered client row.
        monkeypatch.setattr(h.torrent_repo, "save_torrent_outcome", save)
        advance = h.torrent_repo.acquisitions.advance

        async def block_on_claim(item, state, **changes):
            await advance(item, state, **changes)
            if state == "dispatched":
                h.torrent_repo.blocked_hashes.add(saved.hash)

        monkeypatch.setattr(h.torrent_repo.acquisitions, "advance", block_on_claim)
        with pytest.raises(AcquisitionOutcomeUnknownError):
            await reconcile_attempt(
                pending,
                result,
                service=h.service,
                movie_repository=cast(MovieRepository, h.movie_repo),
                show_repository=cast(ShowRepository, h.show_repo),
            )
        assert pending.state == "outcome_unknown"
        assert pending.operation_key
        assert saved.hash in h.torrent_repo.blocked_hashes
        assert not h.movie_repo.movie_files

    # A stale sweep result must not authorize removal.
    async def candidate():
        return [saved]

    monkeypatch.setattr(
        h.torrent_repo, "get_unlinked_torrents", candidate, raising=False
    )
    assert await h.service.remove_unlinked_torrents() == 0
    await h.service.cleanup_torrent_if_orphaned(saved.id)
    assert saved.hash in h.client.payloads
    assert not h.client.removed_hashes
    assert saved.id in h.torrent_repo.torrents
    guard = _sql(TorrentRepository._unlinked())
    assert "acquisition_attempt.job_id = torrent.hash" in guard
    assert "acquisition_attempt.torrent_id = torrent.id" in guard
    assert "IN ('prepared', 'dispatched', 'outcome_unknown')" in guard


@pytest.mark.anyio
@pytest.mark.parametrize("owned", [False, True])
async def test_late_block_removes_only_an_exclusively_owned_new_job(
    monkeypatch: pytest.MonkeyPatch, owned: bool
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from miramedia.exceptions import NoVideoFilesError
    from miramedia.torrents.repository import TorrentRepository

    h = _build_harness()
    result = _indexer_result("Sintel.2010.1080p")
    add = h.client.download_torrent

    def add_then_block(item):
        outcome = add(item)
        h.torrent_repo.blocked_hashes.add(outcome.torrent.hash)
        return outcome

    async def ownership(statement):
        sql = _sql(statement)
        assert "torrent.hash =" in sql
        assert "acquisition_attempt.job_id =" in sql
        assert "acquisition_attempt.revision =" in sql
        assert "acquisition_attempt.id !=" in sql
        return owned

    monkeypatch.setattr(h.client, "download", add_then_block)
    monkeypatch.setattr(h.torrent_repo.db, "scalar", ownership, raising=False)
    repository = TorrentRepository(cast(AsyncSession, h.torrent_repo.db))
    monkeypatch.setattr(
        h.torrent_repo,
        "can_remove_new_job",
        repository.can_remove_new_job,
        raising=False,
    )
    error = NoVideoFilesError if owned else AcquisitionOutcomeUnknownError
    with pytest.raises(error):
        await h.service.download(result, media_type=MediaType.movie, media_id=uuid4())
    row = next(iter(h.torrent_repo.acquisitions.rows.values()))
    assert row.state == ("rejected" if owned else "outcome_unknown")
    assert bool(h.client.payloads) is not owned
    assert bool(h.client.removed_hashes) is owned


@pytest.mark.anyio
@pytest.mark.parametrize("cancel_cleanup", [False, True])
async def test_new_dispatch_waits_for_orphan_removal_inside_a_media_lock(
    monkeypatch: pytest.MonkeyPatch, cancel_cleanup: bool
) -> None:
    import asyncio
    from contextlib import asynccontextmanager

    from miramedia import media_mutation_lock

    h = _build_harness()
    movie = h.movie_repo.add_movie(make_movie(name="Sintel"))
    result = _indexer_result("Sintel.2010.1080p")
    old = h.client.download_torrent(result).torrent
    await h.torrent_repo.save_torrent(old)
    locks = {}
    removing, resume, waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def lock(targets):
        key = tuple(targets)
        mutex = locks.setdefault(key, asyncio.Lock())
        if mutex.locked():
            waiting.set()
        async with mutex:
            yield

    remove = h.service._remove_from_client

    async def delayed_removal(*args, **kwargs):
        removing.set()
        await resume.wait()
        return await remove(*args, **kwargs)

    async def cleanup():
        async with lock([("movie", movie.id)]):
            await h.service.cleanup_torrent_if_orphaned(old.id)

    async def move_library():
        async with lock([("movie", movie.id)]):
            assert not any(
                k[0][0] == "torrent-job" and v.locked() for k, v in locks.items()
            )

    monkeypatch.setattr(media_mutation_lock, "media_mutation_locks", lock)
    monkeypatch.setattr(h.service, "_remove_from_client", delayed_removal)
    async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
        sweeping = tasks.create_task(cleanup())
        await removing.wait()
        if cancel_cleanup:
            sweeping.cancel()
        adding = tasks.create_task(
            h.service.download(
                result,
                media_type=MediaType.movie,
                media_id=movie.id,
                apply_reviewed_library=move_library,
            )
        )
        await waiting.wait()
        assert not adding.done()
        resume.set()

    assert sweeping.cancelled() is cancel_cleanup
    replacement = adding.result()
    assert replacement.owns_client_resource
    assert replacement.owns_db_row
    assert replacement.torrent.id != old.id
    assert replacement.torrent.hash in h.client.payloads
    assert h.client.removed_hashes == [old.hash]


@pytest.mark.anyio
async def test_stale_add_cannot_remove_the_job_that_recovery_claimed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from copy import copy

    h = _build_harness()
    acquired = await h.service.download(
        _indexer_result("Sintel.2010.1080p"),
        media_type=MediaType.movie,
        media_id=uuid4(),
    )
    assert acquired.attempt
    ledger = h.torrent_repo.acquisitions
    # Recovery acquired a fresh copy of the same row during a stalled link.
    recovering = copy(acquired.attempt)
    ledger.rows[recovering.id] = recovering
    await ledger.advance(recovering, "dispatched")
    advance = ledger.advance

    async def compare_and_swap(item, state, **changes):
        if ledger.rows[item.id].revision != item.revision:
            raise ConflictError
        await advance(item, state, **changes)

    monkeypatch.setattr(ledger, "advance", compare_and_swap)
    assert not await h.service._cleanup_after_link_failure(
        acquisition=acquired,
        media_type=MediaType.movie,
        links_inserted=[],
        show_repository=None,
        movie_repository=cast(MovieRepository, h.movie_repo),
    )
    assert acquired.torrent.id in h.torrent_repo.torrents
    assert acquired.torrent.hash in h.client.payloads
    assert not h.client.removed_hashes
