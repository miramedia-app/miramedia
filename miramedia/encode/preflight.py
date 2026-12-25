"""Bounded read-only encode preview.

The preview walks the same imported movie files and episode files as
``EncodeService.scan_library``. It evaluates ``file_matches_policy`` with a
config copy taken at the start of the run. It does not enqueue jobs, start
ffmpeg, write library or temp media, or read ``EncodeStatus.ffmpeg_available``.
Native encoding can stay disabled. That flag is not a preview gate.

ffmpeg maps every matching audio stream with ``-map 0:a?``. The specifier
``0:a`` selects all audio streams from input 0. A trailing ``?`` makes the
map optional when no audio stream matches
(https://www.ffmpeg.org/ffmpeg-all.html). This is not a first-audio-only map.
When the frozen audio target is ``aac``, every mapped audio stream becomes
stereo AAC at 160 kbps. Otherwise those streams are copied.

``analyze_async`` can return filename-derived facts after a native probe
failure. ``analyze`` uses the filename when ffprobe is missing, the
native parse fails, or the native probe has no height. A library scan skips
that file, so the preview reports ``probe_failed`` with a ``filename_derived``
caveat and keeps the filename facts. An exception raised by ``analyze_async``
is also ``probe_failed``. That item stores the exception class name, not the
message.

Cancellation is cooperative. The preview checks the cancel event before each
new file. An in-flight ``analyze_async`` is allowed to finish. Cancelling an
await does not stop the blocking thread behind ``asyncio.to_thread``
(https://docs.python.org/3.13/library/asyncio-task.html#asyncio.to_thread).
Do not wrap the probe in ``asyncio.wait_for``. The time budget is also
cooperative. It is not a hard wall-clock deadline.

The selection query closes its database session before an id is yielded.
``EncodeService._resolve_source`` closes its session before filesystem I/O.
The preview stats and probes only after those sessions are closed.

A later slice needs shared run metadata visible to every worker, not a
process-local singleton. That slice also needs one active run across workers,
cancellation ownership, restart recovery, API scopes, OpenAPI, and the
Encodes panel. This module does not add those pieces.
"""

from __future__ import annotations

import asyncio
import logging
import math
import stat
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import UUID

from miramedia.encode.config import EncodeConfig
from miramedia.encode.policy import file_matches_policy
from miramedia.encode.preflight_schemas import (
    PreflightAudioEffect,
    PreflightCaveat,
    PreflightCounts,
    PreflightDisposition,
    PreflightItem,
    PreflightMismatch,
    PreflightPolicy,
    PreflightProbe,
    PreflightProbeSource,
    PreflightRun,
    PreflightStatus,
    PreflightTrackChanges,
    PreflightTruncation,
)
from miramedia.encode.service import (
    EncodeService,
    Kind,
    _is_real_probe,
    iter_imported_file_ids,
    policy_snapshot,
)
from miramedia.torrents.mediainfo import MediaFileInfo, analyze_async

log = logging.getLogger(__name__)

DEFAULT_LIMIT_FILES = 2000
MAX_LIMIT_FILES = 2000
DEFAULT_TIME_BUDGET_SECONDS = 1800
MAX_TIME_BUDGET_SECONDS = 1800

_ITEM_UNKNOWNS: tuple[PreflightCaveat, ...] = (
    "embedded_subtitles_unknown",
    "audio_channels_unknown",
    "hardlink_not_detected",
)
_RUN_CAVEATS: tuple[PreflightCaveat, ...] = (
    "may_be_stale",
    *_ITEM_UNKNOWNS,
    "embedded_subtitles_not_preserved",
)


OnStartCallback = Callable[[PreflightPolicy, datetime], Awaitable[None]]
OnItemCallback = Callable[[PreflightItem], Awaitable[None]]


async def run_preflight(
    service: EncodeService,
    *,
    kind: Kind | None = None,
    limit_files: int = DEFAULT_LIMIT_FILES,
    cancel_event: asyncio.Event | None = None,
    time_budget_seconds: float = DEFAULT_TIME_BUDGET_SECONDS,
    on_start: OnStartCallback | None = None,
    on_item: OnItemCallback | None = None,
) -> PreflightRun:
    """Preview encode policy for imported files. Do not mutate the queue."""
    _validate_bounds(limit_files, time_budget_seconds, kind)
    frozen = service.config.model_copy(deep=True)
    policy = PreflightPolicy.model_validate(policy_snapshot(frozen))
    started_at = datetime.now(UTC)
    started_mono = monotonic()
    items: list[PreflightItem] = []
    status: PreflightStatus = "completed"
    truncation_reason: PreflightTruncation | None = None
    if on_start is not None:
        await on_start(policy, started_at)
    if cancel_event is not None and cancel_event.is_set():
        return _run(
            started_at=started_at,
            status="cancelled",
            policy=policy,
            items=items,
            truncation_reason=None,
        )
    async for file_kind, file_id in iter_imported_file_ids(
        kind=kind,
        identifier_budget=limit_files + 1,
    ):
        if len(items) >= limit_files:
            truncation_reason = "file_cap"
            break
        if cancel_event is not None and cancel_event.is_set():
            status = "cancelled"
            break
        if monotonic() - started_mono >= time_budget_seconds:
            truncation_reason = "time_cap"
            break
        item = await _evaluate_file(service, frozen, file_kind, file_id)
        items.append(item)
        if on_item is not None:
            await on_item(item)
    return _run(
        started_at=started_at,
        status=status,
        policy=policy,
        items=items,
        truncation_reason=truncation_reason,
    )


def _validate_bounds(
    limit_files: int,
    time_budget_seconds: float,
    kind: Kind | None,
) -> None:
    if type(limit_files) is not int or not 1 <= limit_files <= MAX_LIMIT_FILES:
        msg = "limit_files must be an integer from 1 to 2000"
        raise ValueError(msg)
    if (
        isinstance(time_budget_seconds, bool)
        or not isinstance(time_budget_seconds, int | float)
        or not math.isfinite(time_budget_seconds)
        or not 0 < time_budget_seconds <= MAX_TIME_BUDGET_SECONDS
    ):
        msg = "time_budget_seconds must be a number above 0 through 1800"
        raise ValueError(msg)
    if kind is not None and kind not in {"movie", "episode"}:
        msg = "kind must be movie or episode"
        raise ValueError(msg)


def _run(
    *,
    started_at: datetime,
    status: PreflightStatus,
    policy: PreflightPolicy,
    items: list[PreflightItem],
    truncation_reason: PreflightTruncation | None,
) -> PreflightRun:
    counts = PreflightCounts(
        matches=sum(item.disposition == "matches" for item in items),
        skipped_hdr=sum(item.disposition == "skipped_hdr" for item in items),
        would_encode=sum(item.disposition == "would_encode" for item in items),
        probe_failed=sum(item.disposition == "probe_failed" for item in items),
        source_missing=sum(item.disposition == "source_missing" for item in items),
    )
    return PreflightRun(
        schema_version=1,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        status=status,
        policy=policy,
        processed_count=len(items),
        counts=counts,
        items=items,
        truncated=truncation_reason is not None,
        truncation_reason=truncation_reason,
        caveats=list(_RUN_CAVEATS),
    )


async def _evaluate_file(
    service: EncodeService,
    frozen: EncodeConfig,
    kind: Kind,
    file_id: UUID,
) -> PreflightItem:
    source = await service._resolve_source(kind, file_id)
    if source is None:
        return _plain_item(kind, file_id, "source_missing")
    try:
        size = await asyncio.to_thread(_regular_file_size, source)
    except OSError as exc:
        return _plain_item(
            kind,
            file_id,
            "probe_failed",
            error_class=type(exc).__name__,
        )
    if size is None:
        return _plain_item(kind, file_id, "source_missing")
    try:
        info = await analyze_async(source)
    except Exception as exc:
        log.warning("Encode preview probe failed (%s)", type(exc).__name__)
        return _plain_item(
            kind,
            file_id,
            "probe_failed",
            source_size_bytes=size,
            error_class=type(exc).__name__,
        )
    return _policy_item(kind, file_id, info, frozen, size)


def _regular_file_size(path: Path) -> int | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_size


def _policy_item(
    kind: Kind,
    file_id: UUID,
    info: MediaFileInfo,
    frozen: EncodeConfig,
    size: int,
) -> PreflightItem:
    caveats = list(_ITEM_UNKNOWNS)
    if info.source == "filename":
        caveats.append("filename_derived")
    probed = _probe(info)
    if not _is_real_probe(info):
        return _item(
            kind,
            file_id,
            "probe_failed",
            source_size_bytes=size,
            probed=probed,
            caveats=caveats,
        )
    matches, reason = file_matches_policy(info, frozen)
    if matches:
        return _item(
            kind,
            file_id,
            "matches",
            source_size_bytes=size,
            probed=probed,
            caveats=caveats,
        )
    if reason == "hdr":
        return _item(
            kind,
            file_id,
            "skipped_hdr",
            source_size_bytes=size,
            probed=probed,
            caveats=caveats,
        )
    return _item(
        kind,
        file_id,
        "would_encode",
        mismatch_reason=_mismatch(reason),
        source_size_bytes=size,
        probed=probed,
        track_changes=_track_changes(info, frozen),
        caveats=caveats,
    )


def _mismatch(reason: str) -> PreflightMismatch:
    if reason == "codec":
        return "codec"
    if reason == "audio":
        return "audio"
    if reason == "container":
        return "container"
    if reason == "height":
        return "height"
    msg = "Unexpected encode policy reason"
    raise RuntimeError(msg)


def _probe(info: MediaFileInfo) -> PreflightProbe:
    return PreflightProbe(
        video_codec=info.video_codec,
        audio_codec=info.audio_codec,
        container=info.container,
        height=info.height,
        hdr=info.hdr,
        source=_probe_source(info.source),
    )


def _probe_source(value: str) -> PreflightProbeSource:
    if value == "mediainfo":
        return "mediainfo"
    if value == "filename":
        return "filename"
    return "unknown"


def _track_changes(info: MediaFileInfo, frozen: EncodeConfig) -> PreflightTrackChanges:
    audio: PreflightAudioEffect = (
        "reencode_all_mapped_audio_to_aac_stereo"
        if frozen.target_audio_codec == "aac"
        else "copy_all_mapped_audio"
    )
    downscale = bool(
        frozen.max_height > 0
        and info.height is not None
        and info.height > frozen.max_height
    )
    return PreflightTrackChanges(
        video_codec=frozen.target_video_codec,
        downscale=downscale,
        audio=audio,
        container=frozen.target_container,
    )


def _plain_item(
    kind: Kind,
    file_id: UUID,
    disposition: PreflightDisposition,
    *,
    source_size_bytes: int | None = None,
    error_class: str | None = None,
) -> PreflightItem:
    return _item(
        kind,
        file_id,
        disposition,
        source_size_bytes=source_size_bytes,
        error_class=error_class,
        caveats=list(_ITEM_UNKNOWNS),
    )


def _item(
    kind: Kind,
    file_id: UUID,
    disposition: PreflightDisposition,
    *,
    mismatch_reason: PreflightMismatch | None = None,
    source_size_bytes: int | None = None,
    probed: PreflightProbe | None = None,
    track_changes: PreflightTrackChanges | None = None,
    caveats: list[PreflightCaveat],
    error_class: str | None = None,
) -> PreflightItem:
    return PreflightItem(
        kind=kind,
        file_id=file_id,
        disposition=disposition,
        mismatch_reason=mismatch_reason,
        source_size_bytes=source_size_bytes,
        probed=probed,
        track_changes=track_changes,
        caveats=caveats,
        error_class=error_class,
    )
