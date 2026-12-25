from __future__ import annotations

from pathlib import Path

from miramedia.encode.config import _PRESETS


def build_ffmpeg_cmd(
    *,
    ffmpeg: str,
    source: Path,
    working: Path,
    snapshot: dict,
    source_height: int | None,
) -> list[str]:
    video_codec = snapshot.get("target_video_codec", "h264")
    codec = {"h264": "libx264", "h265": "libx265"}.get(video_codec)
    if codec is None:
        msg = "Unsupported target video codec"
        raise ValueError(msg)
    preset = snapshot.get("preset", "medium")
    if preset not in _PRESETS:
        msg = "Unsupported ffmpeg preset"
        raise ValueError(msg)
    crf = int(snapshot.get("crf", 20))
    if not 0 <= crf <= 51:
        msg = "CRF must be from 0 to 51"
        raise ValueError(msg)
    # ``file:`` keeps ffmpeg from reading a media name with a colon as a protocol.
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-progress",
        "pipe:1",
        "-nostats",
        "-i",
        f"file:{source}",
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-c:v",
        codec,
        "-preset",
        preset,
        "-crf",
        str(crf),
    ]
    max_height = int(snapshot.get("max_height", 0))
    if max_height > 0 and source_height is not None and source_height > max_height:
        cmd.extend(["-vf", f"scale=-2:{max_height}"])
    if snapshot.get("target_audio_codec", "aac") == "aac":
        cmd.extend(["-c:a", "aac", "-b:a", "160k", "-ac", "2"])
    else:
        cmd.extend(["-c:a", "copy"])
    if working.suffix.lower() == ".mp4":
        cmd.extend(["-movflags", "+faststart"])
    cmd.append(f"file:{working}")
    return cmd


def _progress_from_out_time_us(value: str, duration_ms: int | None) -> dict:
    """Parse out_time_us or legacy out_time_ms (both are microsecond PTS)."""
    try:
        ms = int(value) // 1000
    except ValueError:
        return {}
    out: dict = {"out_time_ms": ms}
    if duration_ms and duration_ms > 0:
        out["percent"] = min(99.9, 100 * ms / duration_ms)
    return out


def parse_progress_line(line: str, duration_ms: int | None) -> dict:
    key, sep, value = line.strip().partition("=")
    if not sep:
        return {}
    key, value = key.strip(), value.strip()
    if key in {"out_time_us", "out_time_ms"}:
        return _progress_from_out_time_us(value, duration_ms)
    if key == "progress":
        return {"percent": 100.0} if value == "end" else {}
    if key in {"fps", "speed"}:
        return {key: value}
    return {}
