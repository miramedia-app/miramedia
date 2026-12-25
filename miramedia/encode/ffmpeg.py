from __future__ import annotations

from pathlib import Path

from miramedia.encode.config import _PRESETS, HardwareEncodeConfig


def _software_video_args(snapshot: dict, max_height: int) -> list[str]:
    codec = {"h264": "libx264", "h265": "libx265"}[snapshot["target_video_codec"]]
    preset = snapshot.get("preset", "medium")
    if preset not in _PRESETS:
        msg = "Unsupported ffmpeg preset"
        raise ValueError(msg)
    args = ["-c:v", codec, "-preset", preset, "-crf", str(snapshot.get("crf", 20))]
    if max_height:
        args.extend(["-vf", f"scale=-2:{max_height}"])
    return args


def hardware_input_args(hardware: HardwareEncodeConfig) -> list[str]:
    if hardware.encoder == "vaapi":
        return ["-vaapi_device", hardware.device]
    return []


def hardware_video_args(
    hardware: HardwareEncodeConfig,
    video_codec: str,
    *,
    quality: int | None = None,
    max_height: int = 0,
) -> list[str]:
    """Return the arguments of the video encoder. The processor decodes the source.

    Not each graphics processor reads each source, and a mix of both paths fails.
    H.264 gets 8 bits, because these encoders do not have it with 10 bits.
    """
    quality = quality or hardware.quality
    formats = "nv12" if video_codec == "h264" else "nv12|p010le"
    filters = [f"scale=-2:{max_height}"] if max_height else []
    filters.append(f"format={formats}")
    if hardware.encoder == "vaapi":
        filters.append("hwupload")
        rate = ["-rc_mode", "CQP", "-qp", str(quality)]
        if hardware.low_power:
            rate.extend(["-low_power", "1"])
    elif hardware.encoder == "nvenc":
        rate = ["-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    else:
        # This scale goes from 1 to 100, and 100 is the best.
        rate = ["-q:v", str(round(100 - quality * 100 / 52))]
    codec = {"h264": "h264", "h265": "hevc"}[video_codec]
    return ["-vf", ",".join(filters), "-c:v", f"{codec}_{hardware.encoder}", *rate]


def build_ffmpeg_cmd(
    *,
    ffmpeg: str,
    source: Path,
    working: Path,
    snapshot: dict,
    source_height: int | None,
    hardware: HardwareEncodeConfig | None = None,
) -> list[str]:
    snapshot = {"target_video_codec": "h264", **snapshot}
    if snapshot["target_video_codec"] not in {"h264", "h265"}:
        msg = "Unsupported target video codec"
        raise ValueError(msg)
    quality = int(snapshot.get("crf", 20))
    if not 0 <= quality <= 51:
        msg = "CRF must be from 0 to 51"
        raise ValueError(msg)
    max_height = int(snapshot.get("max_height", 0))
    if source_height is None or source_height <= max_height:
        max_height = 0
    if hardware is None:
        input_args = []
        video_args = _software_video_args(snapshot, max_height)
    else:
        input_args = hardware_input_args(hardware)
        video_args = hardware_video_args(
            hardware,
            snapshot["target_video_codec"],
            quality=quality,
            max_height=max_height,
        )
    # ``file:`` keeps ffmpeg from reading a media name with a colon as a protocol.
    cmd = [
        *(ffmpeg, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats"),
        *input_args,
        *("-i", f"file:{source}", "-map", "0:v:0", "-map", "0:a?"),
        *video_args,
    ]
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
