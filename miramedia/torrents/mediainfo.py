"""Optional ffprobe-backed file analysis.

Runs ``ffprobe`` (JSON output) so we can pull authoritative resolution, codec,
duration, and HDR info from real files (rather than guessing from the
filename). Falls back to filename parsing via :mod:`miramedia.torrents.parsing`
when ffprobe isn't installed on the host or fails on a file.

Codec and container values are mapped to the MediaInfo-style names this module
produced historically (``AVC``, ``HEVC``, ``Matroska`` ...) so downstream
normalisation (``normalize_codec`` / ``normalize_container``) is unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from miramedia.torrents.parsing import ReleaseInfo, parse_release
from miramedia.torrents.schemas import Quality

log = logging.getLogger(__name__)

# Cap concurrent ffprobe invocations. Each probe is a blocking subprocess that
# does heavy file IO — a bulk import (e.g. a fresh library scan
# fanning out across hundreds of files) without a cap saturates the NAS disk
# queue and starves user-facing requests of threadpool slots. Sized for
# spinning-rust NAS by default; bump on SSD arrays.
_MEDIAINFO_CONCURRENCY = max(1, int(os.getenv("MIRAMEDIA_MEDIAINFO_CONCURRENCY", "2")))
_MEDIAINFO_SEM: asyncio.Semaphore | None = None


def _get_mediainfo_semaphore() -> asyncio.Semaphore:
    """Lazy-init so the semaphore binds to the running event loop.

    Constructing at import would attach it to whichever loop happened to be
    current at import time, which produces "different loop" errors when the
    task body runs under a different loop (the task runtime's, etc.).
    """
    global _MEDIAINFO_SEM
    if _MEDIAINFO_SEM is None:
        _MEDIAINFO_SEM = asyncio.Semaphore(_MEDIAINFO_CONCURRENCY)
    return _MEDIAINFO_SEM


@dataclass
class MediaFileInfo:
    """Authoritative info about a media file."""

    quality: Quality = Quality.unknown
    height: int | None = None
    width: int | None = None
    duration_s: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    container: str | None = None
    hdr: bool = False
    # Streams inside the file. None when no probe read the file.
    subtitle_streams: int | None = None
    source: str = "unknown"  # "mediainfo" (ffprobe) | "filename" | "unknown"
    extra: dict = field(default_factory=dict)


def _quality_from_height(height: int | None) -> Quality:
    if height is None:
        return Quality.unknown
    if height >= 2000:
        return Quality.uhd
    if height >= 1000:
        return Quality.fullhd
    if height >= 700:
        return Quality.hd
    if height > 0:
        return Quality.sd
    return Quality.unknown


_FFPROBE = "ffprobe"
_FFPROBE_TIMEOUT_S = 60.0
_FFPROBE_VERSION_TIMEOUT_S = 10.0

# ffprobe ``codec_name`` -> MediaInfo ``Format`` for the codecs we care about.
_VIDEO_CODEC_NAMES = {
    "h264": "AVC",
    "hevc": "HEVC",
    "av1": "AV1",
    "vp9": "VP9",
    "vp8": "VP8",
    "mpeg4": "MPEG-4 Visual",
    "vc1": "VC-1",
    "mpeg2video": "MPEG Video",
    "mpeg1video": "MPEG Video",
}
_AUDIO_CODEC_NAMES = {
    "aac": "AAC",
    "ac3": "AC-3",
    "eac3": "E-AC-3",
    "dts": "DTS",
    "truehd": "MLP FBA",
    "mlp": "MLP",
    "flac": "FLAC",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "mp3": "MPEG Audio",
    "mp2": "MPEG Audio",
    "alac": "ALAC",
}
# ffprobe ``format_name`` is a comma list of demuxer aliases.
_CONTAINER_NAMES = {
    "mov": "MPEG-4",
    "mp4": "MPEG-4",
    "avi": "AVI",
    "mpegts": "MPEG-TS",
    "mpeg": "MPEG-PS",
    "ogg": "Ogg",
    "flv": "Flash Video",
    "asf": "Windows Media",
}
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
_HDR_SIDE_DATA_MARKERS = (
    "dovi",
    "dolby vision",
    "mastering display",
    "content light level",
    "hdr dynamic metadata",
)


@lru_cache(maxsize=1)
def _ffprobe_available() -> bool:
    """Probe once whether a working ``ffprobe`` binary is on PATH."""
    try:
        binary = shutil.which(_FFPROBE)
        available = False
        if binary:
            result = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [binary, "-version"],
                capture_output=True,
                check=False,
                timeout=_FFPROBE_VERSION_TIMEOUT_S,
            )
            available = result.returncode == 0
    except Exception:  # noqa: BLE001
        available = False
    if not available:
        log.info("ffprobe unavailable, falling back to filename parsing")
    return available


def _run_ffprobe(path: Path) -> dict[str, Any]:
    """Run ffprobe on ``path`` and return the decoded JSON object.

    Raises on a missing binary, non-zero exit, timeout, or malformed output.
    """
    result = subprocess.run(  # noqa: S603 - argv list, no shell
        [
            _FFPROBE,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            # ``file:`` keeps ffprobe from reading a name such as
            # ``concat:…`` or ``http://…`` as a protocol (names come from torrents).
            "-i",
            f"file:{path}",
        ],
        capture_output=True,
        check=False,
        timeout=_FFPROBE_TIMEOUT_S,
    )
    if result.returncode != 0:
        msg = (
            f"ffprobe exited {result.returncode}: "
            + result.stderr.decode("utf-8", errors="replace").strip()[:500]
        )
        raise RuntimeError(msg)
    data = json.loads(result.stdout.decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        msg = "ffprobe returned non-object JSON"
        raise TypeError(msg)
    return data


def _as_int(value: str | float | None) -> int | None:
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number or None


def _is_hdr(video: dict[str, Any]) -> bool:
    """HDR10/PQ, HLG, Dolby Vision, static HDR metadata, or BT.2020 primaries.

    Mirrors the old MediaInfo rule (any ``HDR format`` or BT.2020 primaries).
    """
    if video.get("color_transfer") in _HDR_TRANSFERS:
        return True
    if str(video.get("color_primaries") or "").startswith("bt2020"):
        return True
    for entry in video.get("side_data_list") or []:
        kind = str(entry.get("side_data_type") or "").lower() if entry else ""
        if any(marker in kind for marker in _HDR_SIDE_DATA_MARKERS):
            return True
    return False


def _container_name(fmt: dict[str, Any], path: Path) -> str | None:
    names = [n.strip() for n in str(fmt.get("format_name") or "").split(",") if n]
    if not names:
        return None
    if "matroska" in names:
        return "WebM" if path.suffix.lower() == ".webm" else "Matroska"
    for name in names:
        if name in _CONTAINER_NAMES:
            return _CONTAINER_NAMES[name]
    return names[0].upper()


def _codec_name(stream: dict[str, Any] | None, table: dict[str, str]) -> str | None:
    if not stream:
        return None
    raw = str(stream.get("codec_name") or "").lower()
    if not raw:
        return None
    if raw in table:
        return table[raw]
    if raw.startswith("pcm_"):
        return "PCM"
    return raw.upper()


def _parse_with_ffprobe(path: Path) -> MediaFileInfo | None:
    if not _ffprobe_available():
        return None

    try:
        data = _run_ffprobe(path)
    except Exception:
        log.exception("ffprobe parse failed for %s", path)
        return None

    streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    raw_fmt = data.get("format")
    fmt: dict[str, Any] = raw_fmt if isinstance(raw_fmt, dict) else {}

    # Cover art is exposed as a video stream by ffprobe; MediaInfo reported it
    # as an Image track, so skip attached pictures.
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    height = _as_int(video.get("height")) if video else None
    width = _as_int(video.get("width")) if video else None
    try:
        duration = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0

    return MediaFileInfo(
        quality=_quality_from_height(height),
        height=height,
        width=width,
        duration_s=duration if duration > 0 else None,
        video_codec=_codec_name(video, _VIDEO_CODEC_NAMES),
        audio_codec=_codec_name(audio, _AUDIO_CODEC_NAMES),
        container=_container_name(fmt, path),
        hdr=_is_hdr(video) if video else False,
        subtitle_streams=sum(s.get("codec_type") == "subtitle" for s in streams),
        source="mediainfo",
    )


def _first_str(value: str | list[str] | None) -> str | None:
    """Coerce a guessit codec value to a single string.

    guessit returns a LIST when a name carries several tokens for the same
    property (see :func:`miramedia.torrents.parsing._normalize_token`). The
    raw ``MediaFileInfo`` codec fields hold a single string, so pick the first
    token. Returns ``None`` when absent.
    """
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _parse_with_filename(
    path: Path, fallback_title: str | None = None
) -> MediaFileInfo:
    info: ReleaseInfo = parse_release(path.name)
    quality = info.quality
    if quality == Quality.unknown and fallback_title:
        quality = parse_release(fallback_title).quality
    return MediaFileInfo(
        quality=quality,
        height=info.height,
        video_codec=_first_str(info.video_codec),
        audio_codec=_first_str(info.audio_codec),
        container=info.container or path.suffix.lstrip(".").lower(),
        source="filename",
    )


def analyze(path: Path, *, fallback_title: str | None = None) -> MediaFileInfo:
    """Inspect ``path`` and return a :class:`MediaFileInfo`.

    Prefers ffprobe for accuracy; falls back to filename parsing if the
    binary isn't available, the probe fails, or ffprobe couldn't infer
    a height.
    """
    if path.exists() and path.is_file():
        from_mediainfo = _parse_with_ffprobe(path)
        if from_mediainfo and from_mediainfo.height:
            return from_mediainfo

    return _parse_with_filename(path, fallback_title=fallback_title)


def detect_quality(path: Path, *, fallback_title: str | None = None) -> Quality:
    """Convenience wrapper returning just the Quality enum."""
    return analyze(path, fallback_title=fallback_title).quality


async def analyze_async(
    path: Path, *, fallback_title: str | None = None
) -> MediaFileInfo:
    """Async wrapper around :func:`analyze` that respects the global
    ffprobe concurrency cap (``MIRAMEDIA_MEDIAINFO_CONCURRENCY``).

    Prefer this from async callers over a bare ``asyncio.to_thread(analyze, ...)``
    so a bulk import doesn't spawn N concurrent ffprobe processes.
    """
    sem = _get_mediainfo_semaphore()
    async with sem:
        return await asyncio.to_thread(analyze, path, fallback_title=fallback_title)


async def detect_quality_async(
    path: Path, *, fallback_title: str | None = None
) -> Quality:
    """Async wrapper around :func:`detect_quality` honoring the mediainfo cap."""
    sem = _get_mediainfo_semaphore()
    async with sem:
        return await asyncio.to_thread(
            detect_quality, path, fallback_title=fallback_title
        )
