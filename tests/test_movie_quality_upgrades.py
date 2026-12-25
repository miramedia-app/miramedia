"""Movie quality upgrade comparator and auto-download integration (design 309 Slice A)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from miramedia.config import MiraMediaConfig
from miramedia.file_status import ImportOutcome
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.schemas import MovieFile, MovieId
from miramedia.quality_upgrades import (
    UpgradeRule,
    quality_option_name_to_quality,
    resolve_upgrade_cutoff_quality,
    upgrade_rule,
)
from miramedia.torrents.schemas import Quality
from tests.fakes import build_movie_service, run_async
from tests.fakes.repositories import FakeMovieRepository, make_movie


def _indexer_result(title: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=f"magnet:?xt=urn:btih:{hash(title) & 0xFFFFFFFF:08x}",
        seeders=10,
        flags=[],
        size=2_000_000_000,
        usenet=False,
        age=1,
        indexer="x",
    )


def _file(quality: Quality, **values) -> MovieFile:
    return MovieFile(
        movie_id=MovieId(uuid.uuid4()), quality=quality, torrent_id=None, **values
    )


class TestQualityUpgradeRule:
    @pytest.mark.parametrize(
        ("enabled", "override", "expected"),
        [
            (False, None, False),
            (False, True, True),
            (False, False, False),
            (True, None, True),
            (True, True, True),
            (True, False, False),
        ],
    )
    def test_the_value_of_the_title_wins(
        self, enabled: bool, override: bool | None, expected: bool
    ) -> None:
        movie = make_movie(quality_upgrades=override)
        rule = upgrade_rule(movie, MiraMediaConfig(), enabled=enabled)
        assert (rule is not None) is expected

    def test_only_a_better_resolution_up_to_the_cutoff(self) -> None:
        rule = UpgradeRule(cutoff=Quality.fullhd)
        files = [_file(Quality.unknown), _file(Quality.hd), _file(Quality.sd)]
        best = rule.best(files)
        assert best is not None
        assert not rule.satisfied(best)
        releases = [
            _indexer_result(title)
            for title in (
                "Movie.480p",
                "Movie.720p.HDR.HEVC",
                "Movie.1080p.BluRay",
                "Movie.2160p.UHD",
                "Movie.Unknown",
            )
        ]
        better = rule.better(releases, best, files)
        assert [r.title for r in better] == ["Movie.1080p.BluRay"]
        assert rule.variant(better[0], files) == ""
        full = rule.best([_file(Quality.fullhd)])
        assert full is not None
        assert rule.satisfied(full)

    def test_an_unknown_file_gives_no_grade(self) -> None:
        assert UpgradeRule(cutoff=Quality.uhd).best([_file(Quality.unknown)]) is None

    @pytest.mark.parametrize(
        ("file", "title", "variant"),
        [
            ({"codec": "h264"}, "Movie.1080p.x265", "h265"),
            ({"codec": "h264"}, "Movie.1080p.DV.HEVC", "hdr-h265"),
            ({"codec": "h265"}, "Movie.1080p.HDR10+.AV1", "hdr-av1"),
            ({"codec": "h265", "hdr": True}, "Movie.1080p.HDR.HEVC", None),
            ({"codec": "h265"}, "Movie.1080p.AV1", None),
            ({"codec": "h264"}, "Movie.1080p.DVDRip.x264", None),
            # Nobody examined the file, so its codec is unknown.
            ({}, "Movie.1080p.HDR.HEVC", None),
        ],
    )
    def test_codec_and_hdr_at_the_same_resolution(
        self, file: dict, title: str, variant: str | None
    ) -> None:
        rule = UpgradeRule(cutoff=Quality.fullhd, codec_hdr=True)
        files = [_file(Quality.fullhd, **file)]
        best = rule.best(files)
        assert best is not None
        better = rule.better([_indexer_result(title)], best, files)
        assert [rule.variant(r, files) for r in better] == (
            [] if variant is None else [variant]
        )

    def test_resolve_cutoff_prefers_movie_override(self) -> None:
        from miramedia.indexers.config import QualityOption

        cutoff = resolve_upgrade_cutoff_quality(
            title_cutoff_name="720p (HD)",
            global_cutoff_name="1080p (Full HD)",
            quality_options=[
                QualityOption(name="4K (UHD)", keywords=["2160p"], enabled=True),
            ],
        )
        assert cutoff == Quality.hd

    def test_quality_option_name_mapping(self) -> None:
        assert quality_option_name_to_quality("4K (UHD)") == Quality.uhd
        assert quality_option_name_to_quality("1080p (Full HD)") == Quality.fullhd
        assert quality_option_name_to_quality("720p (HD)") == Quality.hd
        assert quality_option_name_to_quality("SD") == Quality.sd


class TestMovieQualityUpgradeAutoDownload:
    def _bg_movie(self, svc):
        @asynccontextmanager
        async def fake_bg():
            yield svc

        return patch("miramedia.background_services.bg_movie_service", fake_bg)

    def _config_patch(self, *, quality_upgrades: bool = True):
        return patch(
            "miramedia.media_service.MiraMediaConfig",
            return_value=type(
                "Cfg",
                (),
                {
                    "misc": type(
                        "Misc",
                        (),
                        {
                            "quality_upgrades": quality_upgrades,
                            "replace_lost_files": False,
                            "upgrade_until_quality": None,
                            "quality_upgrades_codec_hdr": False,
                            "auto_download_interval_hours": 1,
                        },
                    )(),
                    "indexers": type(
                        "Idx",
                        (),
                        {
                            "quality_options": [
                                type(
                                    "Opt",
                                    (),
                                    {
                                        "name": "4K (UHD)",
                                        "enabled": True,
                                    },
                                )(),
                                type(
                                    "Opt",
                                    (),
                                    {
                                        "name": "1080p (Full HD)",
                                        "enabled": True,
                                    },
                                )(),
                            ],
                        },
                    )(),
                },
            )(),
        )

    def test_default_off_skips_when_downloaded(self) -> None:
        movie = make_movie()
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        svc, _, _ = build_movie_service(movie_repo=movie_repo)
        searched: list[bool] = []

        async def track(*, movie):
            _ = movie
            searched.append(True)
            return []

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=False),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(svc, "get_all_available_torrents_for_movie", track),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert searched == []

    @pytest.mark.parametrize(
        ("variant", "expected"), [("", Quality.uhd), ("extended", Quality.fullhd)]
    )
    def test_missing_path_respects_existing_movie_variant(
        self, variant: str, expected: Quality
    ) -> None:
        from miramedia.media_service import _auto_download_for_movie_impl

        repo = FakeMovieRepository()
        movie = repo.add_movie(make_movie())
        existing = MovieFile(
            movie_id=movie.id,
            quality=Quality.fullhd,
            variant=variant,
            import_status=ImportOutcome.imported,
        )
        run_async(repo.add_movie_file(existing))
        svc, _, _ = build_movie_service(movie_repo=repo)
        candidates = [_indexer_result("Movie.1080p"), _indexer_result("Movie.2160p")]

        async def download(*, public_indexer_result_id, movie, **_):
            result = next(r for r in candidates if r.id == public_indexer_result_id)
            await repo.add_movie_file(
                MovieFile(movie_id=movie.id, quality=result.quality)
            )

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=False),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=False)),
            patch.object(
                svc,
                "get_all_available_torrents_for_movie",
                AsyncMock(return_value=candidates),
            ),
            patch.object(
                svc.torrent_service,
                "filter_deny_listed",
                AsyncMock(return_value=candidates),
            ),
            patch.object(svc, "download_torrent", download),
        ):
            run_async(_auto_download_for_movie_impl(movie, 1))

        assert [(f.quality, f.variant) for f in repo.movie_files.values()] == [
            (Quality.fullhd, variant),
            (expected, ""),
        ]

    def test_upgrade_downloads_strictly_better_candidate(self) -> None:
        movie = make_movie(quality_upgrades=True)
        existing_file = MovieFile(
            id=uuid.uuid4(),
            movie_id=movie.id,
            quality=Quality.hd,
            import_status=ImportOutcome.imported,
        )
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        run_async(movie_repo.add_movie_file(existing_file))
        picked = _indexer_result("Movie.1080p.BluRay.x264")
        svc, _, _ = build_movie_service(movie_repo=movie_repo)

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(
                svc,
                "get_on_disk_movie_files",
                AsyncMock(return_value=[_file(Quality.hd)]),
            ),
            patch.object(
                svc,
                "get_all_available_torrents_for_movie",
                AsyncMock(return_value=[picked, _indexer_result("Movie.720p.HDTV")]),
            ),
            patch.object(
                svc.torrent_service,
                "filter_deny_listed",
                AsyncMock(side_effect=lambda results: results),
            ),
            patch.object(
                svc, "_try_download_first_valid", AsyncMock(return_value=picked)
            ) as mock_download,
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        mock_download.assert_awaited_once()
        assert mock_download.await_args is not None
        passed_results = mock_download.await_args.kwargs["results"]
        assert len(passed_results) == 1
        assert passed_results[0].quality == Quality.fullhd

    def test_satisfied_at_cutoff_skips_indexer_fan_out(self) -> None:
        movie = make_movie(
            quality_upgrades=True,
            upgrade_until_quality="1080p (Full HD)",
        )
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        svc, _, _ = build_movie_service(movie_repo=movie_repo)
        searched: list[bool] = []

        async def track(*, movie):
            _ = movie
            searched.append(True)
            return []

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(
                svc,
                "get_on_disk_movie_files",
                AsyncMock(return_value=[_file(Quality.fullhd)]),
            ),
            patch.object(svc, "get_all_available_torrents_for_movie", track),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert searched == []

    def test_unknown_on_disk_best_skips_upgrade(self) -> None:
        movie = make_movie(quality_upgrades=True)
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        svc, _, _ = build_movie_service(movie_repo=movie_repo)
        searched: list[bool] = []

        async def track(*, movie):
            _ = movie
            searched.append(True)
            return []

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(
                svc,
                "get_on_disk_movie_files",
                AsyncMock(return_value=[_file(Quality.unknown)]),
            ),
            patch.object(svc, "get_all_available_torrents_for_movie", track),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert searched == []

    def test_movie_override_false_blocks_global_on(self) -> None:
        movie = make_movie(quality_upgrades=False)
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        svc, _, _ = build_movie_service(movie_repo=movie_repo)
        searched: list[bool] = []

        async def track(*, movie):
            _ = movie
            searched.append(True)
            return []

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(svc, "get_all_available_torrents_for_movie", track),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert searched == []

    def test_active_torrent_blocks_upgrade(self) -> None:
        movie = make_movie(quality_upgrades=True)
        pending = MovieFile(
            id=uuid.uuid4(),
            movie_id=movie.id,
            quality=Quality.fullhd,
            torrent_id=uuid.uuid4(),
            import_status=ImportOutcome.pending,
        )
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        run_async(movie_repo.add_movie_file(pending))
        svc, _, _ = build_movie_service(movie_repo=movie_repo)
        searched: list[bool] = []

        async def track(*, movie):
            _ = movie
            searched.append(True)
            return []

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(svc, "get_all_available_torrents_for_movie", track),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert searched == []

    def test_upgrade_never_deletes_existing_movie_file_rows(self) -> None:
        movie = make_movie(quality_upgrades=True)
        existing_file = MovieFile(
            id=uuid.uuid4(),
            movie_id=movie.id,
            quality=Quality.hd,
            import_status=ImportOutcome.imported,
            imported_at=datetime.now(UTC),
        )
        movie_repo = FakeMovieRepository()
        movie_repo.add_movie(movie)
        run_async(movie_repo.add_movie_file(existing_file))
        original_files = dict(movie_repo.movie_files)
        picked = _indexer_result("Movie.1080p.BluRay.x264")
        svc, _, _ = build_movie_service(movie_repo=movie_repo)

        with (
            self._bg_movie(svc),
            self._config_patch(quality_upgrades=True),
            patch.object(svc, "is_movie_downloaded", AsyncMock(return_value=True)),
            patch.object(
                svc,
                "get_on_disk_movie_files",
                AsyncMock(return_value=[_file(Quality.hd)]),
            ),
            patch.object(
                svc,
                "get_all_available_torrents_for_movie",
                AsyncMock(return_value=[picked]),
            ),
            patch.object(
                svc.torrent_service,
                "filter_deny_listed",
                AsyncMock(side_effect=lambda results: results),
            ),
            patch.object(
                svc, "_try_download_first_valid", AsyncMock(return_value=picked)
            ),
        ):
            from miramedia.movies.service import _try_auto_download_movie_id_impl

            run_async(_try_auto_download_movie_id_impl(movie.id))

        assert existing_file.id in movie_repo.movie_files
        assert movie_repo.movie_files[existing_file.id].quality == Quality.hd
        assert set(movie_repo.movie_files.keys()) >= set(original_files.keys())
