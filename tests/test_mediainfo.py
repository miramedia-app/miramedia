"""Tests for optional ffprobe availability and analyze()."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from miramedia.torrents.mediainfo import _ffprobe_available, analyze
from miramedia.torrents.schemas import Quality

_UNAVAILABLE_MSG = "ffprobe unavailable, falling back to filename parsing"

Handler = Callable[[list[str]], subprocess.CompletedProcess[bytes]]


@pytest.fixture(autouse=True)
def _clear_ffprobe_cache() -> Iterator[None]:
    _ffprobe_available.cache_clear()
    try:
        yield
    finally:
        _ffprobe_available.cache_clear()


def _ok(stdout: str | bytes = b"", rc: int = 0, stderr: bytes = b""):
    out = stdout.encode() if isinstance(stdout, str) else stdout
    return subprocess.CompletedProcess([], rc, stdout=out, stderr=stderr)


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    probe: Handler | None = None,
    binary: str | None = "/usr/bin/ffprobe",
    version_rc: int = 0,
) -> list[list[str]]:
    """Fake ``shutil.which`` and ``subprocess.run`` inside the module."""
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any):
        assert kwargs.get("timeout"), "ffprobe must run with a timeout"
        assert not kwargs.get("shell")
        calls.append(cmd)
        if "-version" in cmd:
            return _ok(b"ffprobe version 7", rc=version_rc)
        assert probe is not None, "probe must not run"
        return probe(cmd)

    monkeypatch.setattr("miramedia.torrents.mediainfo.shutil.which", lambda _n: binary)
    monkeypatch.setattr("miramedia.torrents.mediainfo.subprocess.run", fake_run)
    return calls


def _video(**over: Any) -> dict[str, Any]:
    stream = {
        "index": 0,
        "codec_name": "h264",
        "codec_type": "video",
        "profile": "High",
        "width": 1920,
        "height": 1080,
        "pix_fmt": "yuv420p",
        "color_range": "tv",
        "color_space": "bt709",
        "color_transfer": "bt709",
        "color_primaries": "bt709",
        "bits_per_raw_sample": "8",
        "disposition": {"default": 1, "attached_pic": 0},
        "tags": {"language": "eng"},
    }
    stream.update(over)
    return stream


def _audio(index: int = 1, codec: str = "aac", lang: str = "eng") -> dict[str, Any]:
    return {
        "index": index,
        "codec_name": codec,
        "codec_type": "audio",
        "channels": 6,
        "tags": {"language": lang},
    }


def _sub(index: int = 2, lang: str = "eng") -> dict[str, Any]:
    return {
        "index": index,
        "codec_name": "subrip",
        "codec_type": "subtitle",
        "tags": {"language": lang},
    }


def _probe_json(
    streams: list[dict[str, Any]],
    *,
    duration: str | None = "3600.000000",
    format_name: str = "matroska,webm",
) -> str:
    fmt: dict[str, Any] = {"format_name": format_name, "nb_streams": len(streams)}
    if duration is not None:
        fmt["duration"] = duration
    return json.dumps({"streams": streams, "format": fmt})


def _serve(payload: str) -> Handler:
    return lambda _cmd: _ok(payload)


def _file(tmp_path: Path, name: str = "ignored-name.mkv") -> Path:
    path = tmp_path / name
    path.write_bytes(b"x")
    return path


def test_unavailable_binary_skips_probe_and_caches_false(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = _install(monkeypatch, binary=None)

    caplog.set_level(logging.INFO)
    paths = [
        _file(tmp_path, "Show.Name.S01E01.1080p.WEB-DL.x265-GROUP.mkv"),
        _file(tmp_path, "Movie.Title.2024.1080p.BluRay.x264-GROUP.mkv"),
    ]

    results = [analyze(path) for path in paths]

    for result in results:
        assert result.source == "filename"
        assert result.quality == Quality.fullhd
        assert result.container == "mkv"

    assert _ffprobe_available() is False
    assert calls == []
    unavailable = [r for r in caplog.records if _UNAVAILABLE_MSG in r.getMessage()]
    assert len(unavailable) == 1
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def test_version_check_nonzero_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _install(monkeypatch, version_rc=1)
    assert analyze(_file(tmp_path, "Show.S01E01.1080p.mkv")).source == "filename"
    assert _ffprobe_available() is False
    assert len(calls) == 1


def test_available_returns_native_metadata_1080p_h264_sdr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = _probe_json([_video(), _audio()])
    calls = _install(monkeypatch, probe=_serve(payload))

    caplog.set_level(logging.INFO)
    path = _file(tmp_path)
    result = analyze(path)

    assert result.source == "mediainfo"
    assert result.quality == Quality.fullhd
    assert result.height == 1080
    assert result.width == 1920
    assert result.video_codec == "AVC"
    assert result.audio_codec == "AAC"
    assert result.container == "Matroska"
    assert result.duration_s == 3600.0
    assert result.hdr is False
    assert not any(_UNAVAILABLE_MSG in r.getMessage() for r in caplog.records)

    probe_cmd = calls[-1]
    assert probe_cmd[0] == "ffprobe"
    assert {"-print_format", "json", "-show_format", "-show_streams"} <= set(probe_cmd)
    # The file: prefix stops ffprobe from reading a torrent file name as a protocol.
    assert probe_cmd[-1] == f"file:{path}"


def test_2160p_hevc_hdr10(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    video = _video(
        codec_name="hevc",
        width=3840,
        height=2160,
        pix_fmt="yuv420p10le",
        bits_per_raw_sample="10",
        color_space="bt2020nc",
        color_transfer="smpte2084",
        color_primaries="bt2020",
        side_data_list=[
            {"side_data_type": "Mastering display metadata"},
            {"side_data_type": "Content light level metadata"},
        ],
    )
    audio = _audio(codec="eac3")
    _install(monkeypatch, probe=_serve(_probe_json([video, audio])))

    result = analyze(_file(tmp_path))

    assert result.quality == Quality.uhd
    assert (result.width, result.height) == (3840, 2160)
    assert result.video_codec == "HEVC"
    assert result.audio_codec == "E-AC-3"
    assert result.hdr is True


def test_dolby_vision_detected_from_side_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = _video(
        codec_name="hevc",
        width=3840,
        height=2160,
        pix_fmt="yuv420p10le",
        side_data_list=[
            {
                "side_data_type": "DOVI configuration record",
                "dv_profile": 8,
                "dv_level": 6,
            }
        ],
    )
    _install(monkeypatch, probe=_serve(_probe_json([video, _audio()])))

    result = analyze(_file(tmp_path))

    assert result.hdr is True
    assert result.video_codec == "HEVC"


def test_hlg_detected_from_transfer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = _video(codec_name="hevc", color_transfer="arib-std-b67")
    _install(monkeypatch, probe=_serve(_probe_json([video])))

    assert analyze(_file(tmp_path)).hdr is True


def test_bt2020_primaries_alone_count_as_hdr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = _video(color_primaries="bt2020", color_transfer="bt709")
    _install(monkeypatch, probe=_serve(_probe_json([video])))

    assert analyze(_file(tmp_path)).hdr is True


def test_av1_codec_and_webm_container(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = _video(codec_name="av1", width=1280, height=720)
    audio = _audio(codec="opus")
    _install(monkeypatch, probe=_serve(_probe_json([video, audio])))

    result = analyze(_file(tmp_path, "clip.webm"))

    assert result.video_codec == "AV1"
    assert result.audio_codec == "Opus"
    assert result.container == "WebM"
    assert result.quality == Quality.hd


def test_mp4_container_and_sd_quality(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = _video(width=720, height=480)
    payload = _probe_json(
        [video, _audio()], format_name="mov,mp4,m4a,3gp,3g2,mj2", duration="90.5"
    )
    _install(monkeypatch, probe=_serve(payload))

    result = analyze(_file(tmp_path, "clip.mp4"))

    assert result.container == "MPEG-4"
    assert result.quality == Quality.sd
    assert result.duration_s == 90.5


def test_first_audio_and_video_chosen_among_many_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cover = _video(
        index=0,
        codec_name="mjpeg",
        width=600,
        height=600,
        disposition={"attached_pic": 1},
    )
    streams = [
        cover,
        _video(index=1),
        _sub(2, "eng"),
        _audio(3, "dts", "jpn"),
        _audio(4, "ac3", "eng"),
        _sub(5, "fre"),
    ]
    _install(monkeypatch, probe=_serve(_probe_json(streams)))

    result = analyze(_file(tmp_path))

    assert result.height == 1080  # not the cover art
    assert result.video_codec == "AVC"
    assert result.audio_codec == "DTS"  # first audio, not subtitle/second audio


def test_missing_duration_is_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install(monkeypatch, probe=_serve(_probe_json([_video()], duration=None)))

    result = analyze(_file(tmp_path))

    assert result.source == "mediainfo"
    assert result.duration_s is None


def test_no_video_stream_falls_back_to_filename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install(monkeypatch, probe=_serve(_probe_json([_audio()])))

    result = analyze(_file(tmp_path, "Show.S01E01.1080p.mkv"))

    assert result.source == "filename"
    assert result.quality == Quality.fullhd


def test_availability_probe_exception_caches_false_without_leaking_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    probe_error = "injected-probe-failure-plan685"

    def run_raises(*_a: object, **_k: object) -> subprocess.CompletedProcess[bytes]:
        raise RuntimeError(probe_error)

    monkeypatch.setattr(
        "miramedia.torrents.mediainfo.shutil.which", lambda _n: "/usr/bin/ffprobe"
    )
    monkeypatch.setattr("miramedia.torrents.mediainfo.subprocess.run", run_raises)

    caplog.set_level(logging.INFO)
    path = _file(tmp_path, "Show.S01E01.1080p.mkv")

    analyze(path)
    analyze(path)

    assert _ffprobe_available() is False
    unavailable = [r for r in caplog.records if _UNAVAILABLE_MSG in r.getMessage()]
    assert len(unavailable) == 1
    assert probe_error not in caplog.text
    assert "Traceback" not in caplog.text


def test_cache_clear_restores_native_path_after_false_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = _probe_json([_video(width=1280, height=720), _audio()], duration="1800.0")
    _install(monkeypatch, probe=_serve(payload), binary=None)

    path = _file(tmp_path, "file.mkv")
    first = analyze(path)
    assert first.source == "filename"
    assert _ffprobe_available() is False

    _install(monkeypatch, probe=_serve(payload), binary="/usr/bin/ffprobe")
    _ffprobe_available.cache_clear()

    second = analyze(path)
    assert second.source == "mediainfo"
    assert second.height == 720
    assert second.duration_s == 1800.0


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(lambda _c: _ok(b"", rc=1, stderr=b"moov atom not found"), id="rc"),
        pytest.param(lambda _c: _ok("{not json"), id="bad-json"),
        pytest.param(lambda _c: _ok("[]"), id="non-object-json"),
        pytest.param(lambda _c: _raise(OSError("fake")), id="oserror"),
        pytest.param(lambda c: _raise(subprocess.TimeoutExpired(c, 60)), id="timeout"),
    ],
)
def test_probe_failure_after_available_falls_back_per_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    failure: Handler,
) -> None:
    _install(monkeypatch, probe=failure)

    caplog.set_level(logging.ERROR)
    result = analyze(_file(tmp_path, "Show.S01E01.1080p.mkv"))

    assert result.source == "filename"
    assert result.quality == Quality.fullhd
    assert _ffprobe_available() is True
    assert any(
        r.levelno == logging.ERROR and "ffprobe parse failed" in r.getMessage()
        for r in caplog.records
    )
    assert not any(_UNAVAILABLE_MSG in r.getMessage() for r in caplog.records)


def _raise(exc: BaseException) -> subprocess.CompletedProcess[bytes]:
    raise exc


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)
def test_real_ffprobe_on_generated_file(tmp_path: Path) -> None:
    out = tmp_path / "tiny.mkv"
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg
    subprocess.run(  # noqa: S603
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=1:r=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-shortest",
            str(out),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    result = analyze(out)

    assert result.source == "mediainfo"
    assert (result.width, result.height) == (320, 240)
    assert result.video_codec == "MPEG-4 Visual"
    assert result.audio_codec == "AAC"
    assert result.container == "Matroska"
    assert result.duration_s is not None
    assert 0.5 < result.duration_s < 2
    assert result.hdr is False


def test_ffprobe_counts_subtitle_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = {"codec_type": "video", "codec_name": "h264", "height": 1080}
    subtitle = {"codec_type": "subtitle", "codec_name": "subrip"}
    _install(monkeypatch, probe=_serve(_probe_json([video, subtitle, subtitle])))
    assert analyze(_file(tmp_path)).subtitle_streams == 2
    _ffprobe_available.cache_clear()
    _install(monkeypatch, binary=None)
    assert analyze(_file(tmp_path)).subtitle_streams is None
