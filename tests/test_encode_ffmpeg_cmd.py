from pathlib import Path

from miramedia.encode.ffmpeg import build_ffmpeg_cmd


def _build(tmp_path: Path, **overrides) -> list[str]:
    source = tmp_path / "source.mkv"
    working = tmp_path / "working.mp4"
    snapshot = {
        "target_video_codec": "h264",
        "target_audio_codec": "aac",
        "max_height": 1080,
        "preset": "fast",
        "crf": 19,
        **overrides,
    }
    return build_ffmpeg_cmd(
        ffmpeg="ffmpeg",
        source=source,
        working=working,
        snapshot=snapshot,
        source_height=2160,
    )


def test_builds_trusted_argv_without_shell_or_full_stream_map(tmp_path: Path) -> None:
    command = _build(tmp_path)
    assert isinstance(command, list)
    assert command.count(str(tmp_path / "source.mkv")) == 1
    assert command[-1] == str(tmp_path / "working.mp4")
    assert "libx264" in command
    assert "+faststart" in command
    assert command[command.index("-map") + 1] == "0:v:0"
    assert "0:a?" in command
    assert "0" not in [
        command[i + 1] for i, item in enumerate(command[:-1]) if item == "-map"
    ]
    assert "scale=-2:1080" in command


def test_audio_copy_and_h265_are_supported(tmp_path: Path) -> None:
    command = _build(tmp_path, target_video_codec="h265", target_audio_codec="copy")
    assert "libx265" in command
    assert command[command.index("-c:a") + 1] == "copy"
    assert "160k" not in command
