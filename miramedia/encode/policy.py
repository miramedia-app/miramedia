from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


def in_schedule_window(now_utc: datetime, start: str, end: str, tz_name: str) -> bool:
    if not start and not end:
        return True
    try:
        zone = ZoneInfo(tz_name) if tz_name else ZoneInfo("UTC")
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("UTC")
    now = now_utc.astimezone(zone).time().replace(tzinfo=None)
    first, last = time.fromisoformat(start), time.fromisoformat(end)
    return first <= now < last if first <= last else now >= first or now < last
