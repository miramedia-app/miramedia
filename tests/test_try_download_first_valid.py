"""Auto-download must skip candidates whose titles cannot be used as paths."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.exceptions import (
    DownloadClientNotConfiguredError,
    NoVideoFilesError,
    UnsafeTorrentTitleError,
)
from miramedia.indexers.schemas import IndexerQueryResult
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.repositories import make_movie, make_show


def _result(title: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=f"magnet:?xt=urn:btih:{title}",
        seeders=10,
        flags=[],
        size=2_000_000_000,
        usenet=False,
        age=1,
        indexer="x",
    )


def test_try_download_first_valid_skips_unsafe_title_and_tries_next() -> None:
    movie = make_movie()
    svc, _, _ = build_movie_service()
    unsafe = _result("Spider-Man: Brand New Day 2026 1080p")
    safe = _result("Spider.Man.Brand.New.Day.2026.1080p")
    downloaded: list[str] = []

    async def _download(*, public_indexer_result_id, movie, **_):  # noqa: ARG001
        if public_indexer_result_id == unsafe.id:
            msg = "colon"
            raise UnsafeTorrentTitleError(msg)
        downloaded.append(str(public_indexer_result_id))
        return MagicMock()

    svc.download_torrent = AsyncMock(side_effect=_download)
    picked = run_async(
        svc._try_download_first_valid(results=[unsafe, safe], movie=movie)
    )
    assert picked is safe
    assert downloaded == [str(safe.id)]


def test_try_download_first_valid_still_skips_no_video() -> None:
    movie = make_movie()
    svc, _, _ = build_movie_service()
    empty = _result("Empty.1080p")
    ok = _result("Real.1080p")

    async def _download(*, public_indexer_result_id, movie, **_):  # noqa: ARG001
        if public_indexer_result_id == empty.id:
            msg = "no video"
            raise NoVideoFilesError(msg)
        return MagicMock()

    svc.download_torrent = AsyncMock(side_effect=_download)
    picked = run_async(svc._try_download_first_valid(results=[empty, ok], movie=movie))
    assert picked is ok


def test_auto_download_first_valid_skips_unsafe_title() -> None:
    show = make_show()
    svc, _, _ = build_show_service()
    unsafe = _result("Show: Title S01E01")
    safe = _result("Show.Title.S01E01")

    async def _download(
        *,
        public_indexer_result_id,
        show_id,
        episode_target=None,  # noqa: ARG001
        **_,
    ):
        assert show_id == show.id
        if public_indexer_result_id == unsafe.id:
            msg = "colon"
            raise UnsafeTorrentTitleError(msg)
        return MagicMock()

    svc.download_torrent = AsyncMock(side_effect=_download)
    picked = run_async(svc._auto_download_first_valid([unsafe, safe], show, "S01E01"))
    assert picked is safe


def test_a_failed_start_tries_the_next_release_but_not_all_of_them() -> None:
    movie = make_movie()
    svc, _, _ = build_movie_service()
    results = [_result(f"Release.{n}.1080p") for n in range(5)]
    broken = {results[0].id}
    tried: list[object] = []

    async def _download(*, public_indexer_result_id, movie, **_):  # noqa: ARG001
        tried.append(public_indexer_result_id)
        if public_indexer_result_id in broken:
            raise ConnectionError

    svc.download_torrent = AsyncMock(side_effect=_download)
    assert run_async(svc._try_download_first_valid(results, movie)) is results[1]

    tried.clear()
    broken.update(r.id for r in results)
    with pytest.raises(ConnectionError):
        run_async(svc._try_download_first_valid(results, movie))
    assert len(tried) == 3


@pytest.mark.parametrize("no_client", [{True}, {False}, {True, False}])
def test_a_release_without_a_client_is_skipped(no_client: set[bool]) -> None:
    movie = make_movie()
    svc, _, _ = build_movie_service()
    usenet, torrent = _result("Usenet.1080p"), _result("Torrent.1080p")
    usenet.usenet = True
    results = [usenet, torrent, _result("Usenet.720p"), _result("Torrent.720p")]
    results[2].usenet = True
    by_id = {r.id: r for r in results}
    tried: list[str] = []

    async def _download(*, public_indexer_result_id, movie, **_):  # noqa: ARG001
        release = by_id[public_indexer_result_id]
        tried.append(release.title)
        if release.usenet in no_client:
            msg = "no client"
            raise DownloadClientNotConfiguredError(msg)

    svc.download_torrent = AsyncMock(side_effect=_download)
    if no_client == {True, False}:
        with pytest.raises(DownloadClientNotConfiguredError):
            run_async(svc._try_download_first_valid(results, movie))
        assert tried == ["Usenet.1080p", "Torrent.1080p"]
    else:
        picked = run_async(svc._try_download_first_valid(results, movie))
        assert picked is (torrent if no_client == {True} else usenet)
    if no_client == {True}:
        assert run_async(svc._try_download_first_valid([usenet], movie)) is None
