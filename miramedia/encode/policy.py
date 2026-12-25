from __future__ import annotations

from datetime import datetime, time, tzinfo

from miramedia.config import configured_timezone
from miramedia.encode.config import EncodeConfig
from miramedia.torrents.mediainfo import MediaFileInfo
from miramedia.torrents.parsing import normalize_codec


def normalize_container(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value in {"matroska", "mkv"}:
        return "mkv"
    if value in {"mpeg-4", "mpeg4", "mp4", "isom", "quicktime"}:
        return "mp4"
    return value


def _normalize_audio(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    return "aac" if value in {"aac", "advanced audio coding"} else normalize_codec(raw)


def file_matches_policy(info: MediaFileInfo, cfg: EncodeConfig) -> tuple[bool, str]:
    if info.hdr and not cfg.reencode_hdr:
        return False, "hdr"
    if normalize_codec(info.video_codec) != cfg.target_video_codec:
        return False, "codec"
    if (
        info.audio_codec
        and cfg.target_audio_codec != "copy"
        and _normalize_audio(info.audio_codec) != cfg.target_audio_codec
    ):
        return False, "audio"
    if (
        cfg.target_container != "keep"
        and normalize_container(info.container) != cfg.target_container
    ):
        return False, "container"
    if cfg.max_height > 0 and (info.height is None or info.height > cfg.max_height):
        return False, "height"
    return True, ""


def in_schedule_window(
    now_utc: datetime, start: str, end: str, zone: tzinfo | None = None
) -> bool:
    """Return whether the window is open. ``zone`` is the configured one by default."""
    if not start and not end:
        return True
    now = now_utc.astimezone(zone or configured_timezone()).time().replace(tzinfo=None)
    first, last = time.fromisoformat(start), time.fromisoformat(end)
    # Equal values are a whole day, not an empty window.
    return first <= now < last if first < last else now >= first or now < last
