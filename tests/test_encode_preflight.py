from __future__ import annotations

import asyncio
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from miramedia.encode.config import EncodeConfig
from miramedia.encode.preflight import run_preflight
from miramedia.encode.preflight_schemas import PreflightItem, PreflightRun
from miramedia.encode.service import EncodeService
from miramedia.movies.models import MovieFile
from miramedia.shows.models import EpisodeFile
from miramedia.torrents.mediainfo import MediaFileInfo

_UNKNOWNS = [
    "audio_channels_unknown",
    "embedded_subtitles_unknown",
    "hardlink_not_detected",
]
_RUN_CAVEATS = [
    "may_be_stale",
    "audio_channels_unknown",
    "embedded_subtitles_not_preserved",
]
_SECRET = "PREVIEW-SECRET-PATH"


@dataclass(frozen=True)
class _Query:
    model_name: str
    limit: int
    returned: int


class _Rows:
    def __init__(self, values: list[UUID]) -> None:
        self.values = values

    def all(self) -> list[UUID]:
        return self.values


class _Pages:
    """Serve imported file ids with the limit and cursor the query requests."""

    def __init__(self, movies: list[UUID], episodes: list[UUID]) -> None:
        self.movies = movies
        self.episodes = episodes
        self.queries: list[_Query] = []
        self.open_sessions = 0
        self.sessions: list[object] = []

    def session(self):
        pages = self

        class Session:
            def __init__(self) -> None:
                self.transaction_open = False

            async def __aenter__(self):
                self.transaction_open = True
                pages.open_sessions += 1
                pages.sessions.append(self)
                return self

            async def __aexit__(self, *_args):
                self.transaction_open = False
                pages.open_sessions -= 1
                return

            async def commit(self):
                self.transaction_open = False

            async def scalars(self, query):
                model = query.column_descriptions[0]["entity"]
                status = _bind(query, "import_status")
                if status != "imported":
                    msg = "preview must select imported files only"
                    raise AssertionError(msg)
                order_sql = str(query.compile(dialect=postgresql.dialect()))
                if "ORDER BY" not in order_sql:
                    msg = "preview must order file ids"
                    raise AssertionError(msg)
                cursor = _bind(query, ".id")
                limit = query._limit_clause.value
                if model is MovieFile:
                    pool = pages.movies
                elif model is EpisodeFile:
                    pool = pages.episodes
                else:
                    msg = "preview query used an unexpected file model"
                    raise AssertionError(msg)
                rows = [
                    file_id for file_id in pool if cursor is None or file_id > cursor
                ]
                page = rows[:limit]
                pages.queries.append(_Query(model.__name__, limit, len(page)))
                return _Rows(page)

        return Session()


def _bind(query, suffix: str):
    for expr in query._where_criteria:
        if str(expr.left).endswith(suffix):
            return expr.right.value
    return None


def _ids(count: int) -> list[UUID]:
    return sorted(uuid4() for _ in range(count))


def _service(**overrides) -> EncodeService:
    native = {"enabled": False}
    for key in ("enabled", "crf", "preset"):
        if key in overrides:
            native[key] = overrides.pop(key)
    service = EncodeService(None)
    service.config = EncodeConfig(native=native, **overrides)
    return service


def _install(monkeypatch, pages: _Pages) -> None:
    from miramedia.encode import service as service_module

    monkeypatch.setattr(
        service_module, "_background_sessionmaker", lambda: pages.session
    )


def _assert_budget(queries: list[_Query], limit_files: int) -> None:
    remaining = limit_files + 1
    assert queries
    for query in queries:
        assert query.limit == min(100, remaining)
        remaining -= query.returned
        assert remaining >= 0


def _assert_report(result: PreflightRun) -> None:
    assert result.schema_version == 1
    assert result.started_at.tzinfo is not None
    assert result.finished_at.tzinfo is not None
    assert result.started_at.utcoffset() == result.finished_at.utcoffset()
    assert result.finished_at >= result.started_at
    assert result.processed_count == len(result.items)
    counts = result.counts
    for name in (
        "matches",
        "skipped_hdr",
        "would_encode",
        "probe_failed",
        "source_missing",
    ):
        assert getattr(counts, name) == sum(
            item.disposition == name for item in result.items
        )
    assert result.truncated is (result.truncation_reason is not None)
    if result.status == "cancelled":
        assert result.truncation_reason is None
    assert result.caveats == _RUN_CAVEATS
    payload = result.model_dump()
    assert "disk_saved" not in payload
    assert "bytes_reclaimed" not in payload
    assert "path" not in payload
    assert _SECRET not in result.model_dump_json()


def _match_info(**overrides) -> MediaFileInfo:
    fields = {
        "height": 1080,
        "video_codec": "h264",
        "audio_codec": "aac",
        "container": "mp4",
        "hdr": False,
        "source": "mediainfo",
    }
    fields.update(overrides)
    return MediaFileInfo(**fields)


class ProbeBoomError(RuntimeError):
    pass


def test_bounds_reject_before_any_query(monkeypatch) -> None:
    def forbid():
        msg = "invalid bounds must not query"
        raise AssertionError(msg)

    from miramedia.encode import service as service_module

    monkeypatch.setattr(service_module, "_background_sessionmaker", forbid)
    service = _service()
    cases = [
        {"limit_files": 0},
        {"limit_files": 2001},
        {"limit_files": True},
        {"limit_files": 1.5},
        {"time_budget_seconds": 0},
        {"time_budget_seconds": -1},
        {"time_budget_seconds": 1800.1},
        {"time_budget_seconds": True},
        {"kind": "show"},
    ]
    for case in cases:
        with pytest.raises(ValueError, match="must be"):
            asyncio.run(run_preflight(service, **case))


def test_hard_caps_are_accepted(monkeypatch) -> None:
    pages = _Pages([], [])
    _install(monkeypatch, pages)
    result = asyncio.run(
        run_preflight(_service(), limit_files=2000, time_budget_seconds=1800)
    )
    _assert_report(result)
    assert result.status == "completed"
    assert result.processed_count == 0
    assert result.truncated is False
    assert [query.limit for query in pages.queries] == [100, 100]


@pytest.mark.parametrize("enabled", [False, True])
def test_preview_dispositions_follow_policy_while_encoding_stays_off(
    tmp_path: Path, monkeypatch, enabled: bool
) -> None:
    from miramedia.encode import preflight as preflight_module
    from miramedia.encode import repository

    movie_ids = _ids(6)
    pages = _Pages(movie_ids, [])
    _install(monkeypatch, pages)
    media = tmp_path / f"{_SECRET}.mkv"
    media.write_bytes(b"media-bytes")
    service = _service(max_height=1080)
    if enabled:
        service.config = EncodeConfig(max_height=1080, native={"enabled": True})
    analyzed: list[UUID] = []

    async def resolve(_kind, file_id):
        assert pages.open_sessions == 0
        if file_id == movie_ids[0]:
            return None
        return media

    async def analyze(path):
        assert pages.open_sessions == 0
        assert path == media
        file_id = movie_ids[len(analyzed) + 1]
        analyzed.append(file_id)
        if file_id == movie_ids[1]:
            raise ProbeBoomError(_SECRET)
        if file_id == movie_ids[2]:
            return _match_info(video_codec="hevc", source="filename")
        if file_id == movie_ids[3]:
            return _match_info(
                video_codec="hevc",
                audio_codec="dts",
                container="matroska",
                height=2160,
                hdr=True,
            )
        if file_id == movie_ids[4]:
            return _match_info()
        return _match_info(audio_codec="dts", height=2160)

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    monkeypatch.setattr(repository, "enqueue", _forbid("enqueue"))
    service._resolve_source = resolve

    result = asyncio.run(run_preflight(service, limit_files=20))
    _assert_report(result)
    assert service.config.enabled is enabled
    assert result.status == "completed"
    assert result.truncated is False
    assert [item.file_id for item in result.items] == movie_ids
    assert [item.disposition for item in result.items] == [
        "source_missing",
        "probe_failed",
        "probe_failed",
        "skipped_hdr",
        "matches",
        "would_encode",
    ]
    missing, failed, named, hdr, match, audio = result.items
    assert missing.source_size_bytes is None
    assert missing.probed is None
    assert missing.error_class is None
    assert missing.caveats == _UNKNOWNS
    assert failed.error_class == "ProbeBoomError"
    assert failed.source_size_bytes == len(b"media-bytes")
    assert failed.probed is None
    assert failed.mismatch_reason is None
    assert named.mismatch_reason is None
    assert named.error_class is None
    assert named.source_size_bytes == len(b"media-bytes")
    assert named.probed is not None
    assert named.probed.source == "filename"
    assert named.caveats == [*_UNKNOWNS[:2], "filename_derived"]
    assert named.hardlink_count == 1
    assert named.track_changes is None
    assert "extra" not in named.probed.model_dump()
    assert hdr.disposition == "skipped_hdr"
    assert hdr.mismatch_reason is None
    assert hdr.track_changes is None
    assert match.track_changes is None
    assert match.probed is not None
    assert match.probed.hdr is False
    assert audio.mismatch_reason == "audio"
    assert audio.track_changes is not None
    assert audio.track_changes.audio == "reencode_all_mapped_audio_to_aac_stereo"
    assert audio.track_changes.embedded_subtitles_preserved is False
    assert audio.track_changes.downscale is True
    assert audio.track_changes.video_codec == "h264"
    assert audio.track_changes.container == "mp4"
    assert audio.source_size_bytes == len(b"media-bytes")
    assert analyzed == movie_ids[1:]


@pytest.mark.parametrize("video_codec", ["h264", "hevc"])
def test_filename_facts_are_never_a_policy_decision(
    tmp_path: Path, monkeypatch, video_codec: str
) -> None:
    from miramedia.encode import preflight as preflight_module

    pages = _Pages(_ids(1), [])
    _install(monkeypatch, pages)
    service = _service()
    info = _match_info(video_codec=video_codec, source="filename")
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, _file_id):
        return clip

    monkeypatch.setattr(preflight_module, "analyze_async", lambda _path: _ready(info))
    monkeypatch.setattr(service, "_resolve_source", resolve)
    result = asyncio.run(run_preflight(service))
    _assert_report(result)
    assert result.counts.probe_failed == 1
    assert result.items[0].disposition == "probe_failed"
    assert "filename_derived" in result.items[0].caveats


def test_item_counts_hard_links_and_embedded_subtitles(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module

    _install(monkeypatch, _Pages(_ids(1), []))
    service = _service()
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")
    (tmp_path / "seed.mkv").hardlink_to(clip)
    info = _match_info(video_codec="hevc", subtitle_streams=3)

    async def resolve(_kind, _file_id):
        return clip

    monkeypatch.setattr(preflight_module, "analyze_async", lambda _path: _ready(info))
    monkeypatch.setattr(service, "_resolve_source", resolve)
    item = asyncio.run(run_preflight(service)).items[0]
    assert item.disposition == "would_encode"
    assert (item.hardlink_count, item.embedded_subtitles) == (2, 3)
    assert item.caveats == ["audio_channels_unknown"]


def test_track_changes_copy_audio_and_unknown_height(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module

    copy_id, unknown_id = _ids(2)
    pages = _Pages([copy_id, unknown_id], [])
    _install(monkeypatch, pages)
    service = _service(
        target_audio_codec="copy", target_container="keep", max_height=1080
    )
    infos = {
        copy_id: _match_info(
            video_codec="hevc", audio_codec="dts", container="matroska", height=1080
        ),
        unknown_id: _match_info(height=None),
    }

    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, _file_id):
        return clip

    async def analyze(_path):
        return infos[resolve.calls.pop(0)]

    resolve.calls = [copy_id, unknown_id]
    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service._resolve_source = resolve

    # The unknown-height file uses the default aac/mp4 policy, so run it alone.
    copy = asyncio.run(run_preflight(service, limit_files=1))
    service.config = _service(max_height=1080).config
    pages.movies = [unknown_id]
    pages.queries.clear()
    unknown = asyncio.run(run_preflight(service, limit_files=1))

    copy_item = copy.items[0]
    assert copy_item.disposition == "would_encode"
    assert copy_item.mismatch_reason == "codec"
    assert copy_item.track_changes is not None
    assert copy_item.track_changes.audio == "copy_all_mapped_audio"
    assert copy_item.track_changes.container == "keep"
    assert copy_item.track_changes.downscale is False
    unknown_item = unknown.items[0]
    assert unknown_item.disposition == "would_encode"
    assert unknown_item.mismatch_reason == "height"
    assert unknown_item.track_changes is not None
    assert unknown_item.track_changes.downscale is False


def test_reencode_hdr_uses_the_frozen_policy_order(tmp_path: Path, monkeypatch) -> None:
    from miramedia.encode import preflight as preflight_module

    file_id = _ids(1)[0]
    pages = _Pages([file_id], [])
    _install(monkeypatch, pages)
    service = _service(reencode_hdr=True)
    info = _match_info(video_codec="hevc", hdr=True)

    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, _file_id):
        return clip

    monkeypatch.setattr(preflight_module, "analyze_async", lambda _path: _ready(info))
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service))
    assert result.items[0].disposition == "would_encode"
    assert result.items[0].mismatch_reason == "codec"
    assert result.items[0].track_changes is not None


async def _ready(info: MediaFileInfo) -> MediaFileInfo:
    return info


def test_deleted_and_non_file_sources_are_missing(tmp_path: Path, monkeypatch) -> None:
    from miramedia.encode import preflight as preflight_module

    deleted_id, directory_id = _ids(2)
    pages = _Pages([deleted_id, directory_id], [])
    _install(monkeypatch, pages)
    deleted = tmp_path / "gone.mkv"
    deleted.write_bytes(b"gone")
    calls = {"analyze": 0}

    async def resolve(_kind, file_id):
        if file_id == deleted_id:
            deleted.unlink()
            return deleted
        return tmp_path

    async def analyze(_path):
        calls["analyze"] += 1
        return _match_info()

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service = _service()
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service))
    assert [item.disposition for item in result.items] == [
        "source_missing",
        "source_missing",
    ]
    assert calls["analyze"] == 0
    assert all(item.source_size_bytes is None for item in result.items)


def test_deleted_row_is_source_missing_and_later_file_still_evaluates(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module
    from miramedia.encode import service as service_module

    deleted_id, later_id = _ids(2)
    pages = _Pages([deleted_id, later_id], [])
    _install(monkeypatch, pages)
    media = tmp_path / "clip.mkv"
    media.write_bytes(b"later-bytes")
    analyzed: list[Path] = []

    async def context(_self, _kind, file_id):
        if file_id == deleted_id:
            msg = "Movie file no longer exists"
            raise ValueError(msg)
        return None, tmp_path, ["clip"], None, None

    def resolve_path(_inventory, _root, _stems):
        assert pages.open_sessions == 0
        return media

    async def analyze(path):
        analyzed.append(path)
        return _match_info(video_codec="hevc")

    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(service_module, "_resolve_source_path", resolve_path)
    monkeypatch.setattr(preflight_module, "analyze_async", analyze)

    result = asyncio.run(run_preflight(_service()))

    _assert_report(result)
    assert result.status == "completed"
    assert [item.file_id for item in result.items] == [deleted_id, later_id]
    assert result.items[0].disposition == "source_missing"
    assert result.items[0].source_size_bytes is None
    assert result.items[0].error_class is None
    assert result.items[1].disposition == "would_encode"
    assert result.items[1].source_size_bytes == len(b"later-bytes")
    assert analyzed == [media]
    assert "no longer exists" not in result.model_dump_json()


@pytest.mark.parametrize(
    ("limit_files", "movies", "episodes"),
    [
        (1, 1, 0),
        (1, 2, 3),
        (99, 99, 0),
        (99, 40, 59),
        (99, 40, 60),
        (100, 100, 0),
        (100, 101, 0),
        (100, 100, 1),
        (101, 101, 0),
        (101, 102, 0),
        (101, 100, 1),
        (101, 100, 2),
    ],
)
def test_file_cap_fetches_one_extra_identifier_and_does_not_probe_it(
    monkeypatch, limit_files: int, movies: int, episodes: int
) -> None:
    movie_ids = _ids(movies)
    episode_ids = _ids(episodes)
    pages = _Pages(movie_ids, episode_ids)
    _install(monkeypatch, pages)
    scan = [("movie", file_id) for file_id in movie_ids] + [
        ("episode", file_id) for file_id in episode_ids
    ]
    resolved: list[tuple[str, UUID]] = []

    async def resolve(kind, file_id):
        assert pages.open_sessions == 0
        resolved.append((kind, file_id))
        return

    async def analyze(_path):
        msg = "missing source must not be probed"
        raise AssertionError(msg)

    from miramedia.encode import preflight as preflight_module

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service = _service()
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service, limit_files=limit_files))
    _assert_budget(pages.queries, limit_files)
    _assert_report(result)
    assert resolved == scan[:limit_files]
    assert result.processed_count == len(resolved)
    assert result.status == "completed"
    assert result.truncated is (len(scan) > limit_files)
    if result.truncated:
        assert result.truncation_reason == "file_cap"
        assert scan[limit_files] not in resolved
    else:
        assert result.truncation_reason is None


def test_default_file_cap_is_2000(monkeypatch) -> None:
    movie_ids = _ids(2001)
    pages = _Pages(movie_ids, [])
    _install(monkeypatch, pages)
    resolved: list[UUID] = []

    async def resolve(_kind, file_id):
        resolved.append(file_id)
        return

    service = _service()
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service))
    _assert_budget(pages.queries, 2000)
    assert resolved == movie_ids[:2000]
    assert result.processed_count == 2000
    assert result.truncated is True
    assert result.truncation_reason == "file_cap"
    assert movie_ids[2000] not in resolved


def test_kind_filter_does_not_fetch_the_other_kind(monkeypatch) -> None:
    pages = _Pages(_ids(3), _ids(2))
    _install(monkeypatch, pages)
    resolved: list[str] = []

    async def resolve(kind, _file_id):
        resolved.append(kind)
        return

    service = _service()
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service, kind="episode", limit_files=10))
    assert resolved == ["episode", "episode"]
    assert {query.model_name for query in pages.queries} == {"EpisodeFile"}
    assert result.processed_count == 2
    assert result.truncated is False


def test_on_start_and_on_item_callbacks_fire_in_order(
    tmp_path: Path, monkeypatch
) -> None:
    file_ids = _ids(2)
    pages = _Pages(file_ids, [])
    _install(monkeypatch, pages)
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")
    events: list[str] = []

    async def resolve(_kind, _file_id):
        return clip

    async def on_start(_policy, _started_at):
        events.append("start")

    async def on_item(_item):
        events.append("item")

    service = _service()
    service._resolve_source = resolve
    asyncio.run(
        run_preflight(
            service,
            limit_files=2,
            on_start=on_start,
            on_item=on_item,
        )
    )
    assert events == ["start", "item", "item"]


def test_cancel_before_a_file_keeps_partial_results(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module

    file_ids = _ids(2)
    pages = _Pages(file_ids, [])
    _install(monkeypatch, pages)
    cancel = asyncio.Event()
    resolved: list[UUID] = []

    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, file_id):
        resolved.append(file_id)
        return clip

    async def analyze(_path):
        cancel.set()
        return _match_info()

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service = _service()
    service._resolve_source = resolve
    mid_run = asyncio.run(run_preflight(service, cancel_event=cancel, limit_files=10))
    assert resolved == [file_ids[0]]
    assert mid_run.status == "cancelled"
    assert mid_run.truncation_reason is None
    assert [item.disposition for item in mid_run.items] == ["matches"]
    _assert_report(mid_run)

    cancel.set()
    resolved.clear()
    pages.queries.clear()
    before = asyncio.run(run_preflight(service, cancel_event=cancel, limit_files=10))
    assert resolved == []
    assert before.status == "cancelled"
    assert before.processed_count == 0
    assert before.items == []


def test_time_budget_lets_the_current_probe_finish(tmp_path: Path, monkeypatch) -> None:
    from miramedia.encode import preflight as preflight_module

    file_ids = _ids(3)
    pages = _Pages(file_ids, [])
    _install(monkeypatch, pages)
    clock = {"now": 0.0}
    resolved: list[UUID] = []

    def monotonic() -> float:
        return clock["now"]

    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, file_id):
        resolved.append(file_id)
        return clip

    async def analyze(_path):
        clock["now"] += 10
        return _match_info()

    monkeypatch.setattr(preflight_module, "monotonic", monotonic)
    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service = _service()
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service, time_budget_seconds=15, limit_files=10))
    assert resolved == file_ids[:2]
    assert result.status == "completed"
    assert result.truncated is True
    assert result.truncation_reason == "time_cap"
    assert [item.disposition for item in result.items] == ["matches", "matches"]
    _assert_report(result)


def test_policy_snapshot_ignores_later_config_changes(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module

    file_ids = _ids(2)
    pages = _Pages(file_ids, [])
    _install(monkeypatch, pages)
    service = _service(crf=18, preset="fast")
    original = service.config

    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"clip")

    async def resolve(_kind, _file_id):
        return clip

    async def analyze(_path):
        original.native.crf = 40
        original.target_video_codec = "h265"
        original.max_height = 480
        return _match_info(height=720)

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service._resolve_source = resolve
    result = asyncio.run(run_preflight(service))
    assert [item.disposition for item in result.items] == ["matches", "matches"]
    assert result.policy.crf == 18
    assert result.policy.preset == "fast"
    assert result.policy.target_video_codec == "h264"
    assert result.policy.max_height == 0
    assert "native" not in result.policy.model_dump()
    assert "enabled" not in result.policy.model_dump()


def test_preview_does_not_mutate_files_queue_or_processes(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module
    from miramedia.encode import repository
    from miramedia.encode.backends.native import NativeEncodeBackend
    from miramedia.encode.manager import EncodeManager

    library = tmp_path / "library"
    nested = library / "movie"
    nested.mkdir(parents=True)
    media = nested / "clip.mkv"
    media.write_bytes(b"keep-these-bytes")
    sidecar = nested / "clip.en.srt"
    sidecar.write_text("subtitle")
    before = _tree(library)
    file_id = _ids(1)[0]
    pages = _Pages([file_id], [])
    _install(monkeypatch, pages)

    async def resolve(_kind, _file_id):
        assert pages.open_sessions == 0
        return media

    async def analyze(path):
        assert path == media
        assert pages.open_sessions == 0
        return _match_info(video_codec="hevc")

    def forbid(label: str):
        def _raise(*_args, **_kwargs):
            msg = label
            raise AssertionError(msg)

        return _raise

    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    for name in (
        "enqueue",
        "pause",
        "request_cancel",
        "retry",
        "claim_next",
        "set_progress",
        "finish",
    ):
        monkeypatch.setattr(repository, name, forbid(name))
    monkeypatch.setattr(subprocess, "Popen", forbid("Popen"))
    monkeypatch.setattr(subprocess, "run", forbid("run"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbid("subprocess"))
    monkeypatch.setattr(shutil, "which", forbid("which"))
    monkeypatch.setattr(EncodeService, "status", forbid("status"))
    monkeypatch.setattr(EncodeManager, "active", forbid("backend"))
    monkeypatch.setattr(NativeEncodeBackend, "start", forbid("ffmpeg"))
    service = _service()
    service._resolve_source = resolve

    result = asyncio.run(run_preflight(service))
    assert _tree(library) == before
    assert result.items[0].disposition == "would_encode"
    assert result.items[0].mismatch_reason == "codec"
    assert result.items[0].source_size_bytes == len(b"keep-these-bytes")
    assert service.config.enabled is False
    _assert_report(result)


def test_source_session_closes_before_filesystem_io(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import preflight as preflight_module
    from miramedia.encode import service as service_module

    file_id = _ids(1)[0]
    pages = _Pages([file_id], [])
    _install(monkeypatch, pages)
    media = tmp_path / "clip.mkv"
    media.write_bytes(b"library-bytes")
    before = _tree(tmp_path)

    async def context(self, _kind, _file_id):
        self.db.transaction_open = True
        return None, tmp_path, ["clip"], None, None

    def resolve_path(_inventory, _root, _stems):
        assert pages.open_sessions == 0
        assert all(not session.transaction_open for session in pages.sessions)
        return media

    async def analyze(path):
        assert path == media
        assert pages.open_sessions == 0
        assert all(not session.transaction_open for session in pages.sessions)
        return _match_info(video_codec="hevc")

    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(service_module, "_resolve_source_path", resolve_path)
    monkeypatch.setattr(preflight_module, "analyze_async", analyze)
    service = _service()

    result = asyncio.run(run_preflight(service))
    assert result.items[0].disposition == "would_encode"
    assert result.items[0].source_size_bytes == len(b"library-bytes")
    assert _tree(tmp_path) == before
    assert asyncio.run(service.scan_library()) == 0


def test_item_schema_rejects_paths_and_extra_facts() -> None:
    file_id = uuid4()
    payload = {
        "kind": "movie",
        "file_id": file_id,
        "disposition": "matches",
        "caveats": _UNKNOWNS,
    }
    item = PreflightItem.model_validate(payload)
    assert item.file_id == file_id
    with pytest.raises(ValidationError):
        PreflightItem.model_validate({**payload, "path": f"/{_SECRET}"})
    with pytest.raises(ValidationError):
        PreflightItem.model_validate({**payload, "error": _SECRET})


def _tree(root: Path) -> list[tuple[str, int, int, bytes]]:
    rows = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            stat = path.stat()
            rows.append(
                (
                    path.relative_to(root).as_posix(),
                    stat.st_size,
                    stat.st_mtime_ns,
                    path.read_bytes(),
                )
            )
    return rows


def _forbid(label: str):
    def _raise(*_args, **_kwargs):
        msg = label
        raise AssertionError(msg)

    return _raise
