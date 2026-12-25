"""Versioned result of a read-only encode preview.

The result is an internal contract for a later API. It is not an HTTP schema.
Items never carry filesystem paths, probe ``extra`` dictionaries, or exception
text. A fact that nobody could read is null and has a caveat. Audio channels stay
unknown because this engine does not probe them.

``-map 0:a?`` selects every matching audio stream from input 0. The trailing
``?`` makes that map optional when the input has no audio stream. It is not a
first-audio-only map (https://www.ffmpeg.org/ffmpeg-all.html).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from miramedia.core.schemas import ResponseModel

PreflightKind = Literal["movie", "episode"]
PreflightDisposition = Literal[
    "matches",
    "skipped_hdr",
    "would_encode",
    "probe_failed",
    "source_missing",
]
PreflightMismatch = Literal["codec", "audio", "container", "height"]
PreflightProbeSource = Literal["mediainfo", "filename", "unknown"]
PreflightAudioEffect = Literal[
    "reencode_all_mapped_audio_to_aac_stereo",
    "copy_all_mapped_audio",
]
PreflightStatus = Literal["completed", "cancelled"]
PreflightTruncation = Literal["file_cap", "time_cap"]
PreflightCaveat = Literal[
    "may_be_stale",
    "embedded_subtitles_unknown",
    "audio_channels_unknown",
    "hardlink_not_detected",
    "embedded_subtitles_not_preserved",
    "filename_derived",
]


class PreflightPolicy(ResponseModel):
    """Encode settings frozen at the start of the run."""

    model_config = ConfigDict(extra="forbid")

    target_video_codec: str
    target_audio_codec: str
    target_container: str
    max_height: int
    reencode_hdr: bool
    max_concurrent: int
    window_start: str
    window_end: str
    scan_interval_hours: int
    replace_only_if_smaller: bool
    crf: int
    preset: str


class PreflightProbe(ResponseModel):
    """Allowlisted probe facts. Filename fallback is a real probe result."""

    model_config = ConfigDict(extra="forbid")

    video_codec: str | None = None
    audio_codec: str | None = None
    container: str | None = None
    height: int | None = None
    hdr: bool
    source: PreflightProbeSource


class PreflightTrackChanges(ResponseModel):
    """Known encode effects. This is not a per-file stream inventory.

    Audio applies to every stream selected by ``-map 0:a?``. AAC mode
    re-encodes those streams to stereo AAC at 160 kbps. Copy mode copies
    those streams. A missing audio stream does not fail the map. Embedded
    subtitle streams are not preserved. ``downscale`` is true only when the
    probed height is known to exceed ``max_height``.
    """

    model_config = ConfigDict(extra="forbid")

    video_codec: str
    downscale: bool
    audio: PreflightAudioEffect
    container: str
    embedded_subtitles_preserved: Literal[False] = False


class PreflightItem(ResponseModel):
    """One imported file considered by the preview."""

    model_config = ConfigDict(extra="forbid")

    kind: PreflightKind
    file_id: UUID
    disposition: PreflightDisposition
    mismatch_reason: PreflightMismatch | None = None
    source_size_bytes: int | None = None
    # Names of the same file on the disk. Above 1, a replacement of the library
    # file does not free the space, because another name keeps the old bytes.
    hardlink_count: int | None = None
    embedded_subtitles: int | None = None
    probed: PreflightProbe | None = None
    track_changes: PreflightTrackChanges | None = None
    caveats: list[PreflightCaveat]
    error_class: str | None = None


class PreflightCounts(ResponseModel):
    """Disposition totals for the files this run evaluated."""

    model_config = ConfigDict(extra="forbid")

    matches: int = 0
    skipped_hdr: int = 0
    would_encode: int = 0
    probe_failed: int = 0
    source_missing: int = 0


class PreflightRun(BaseModel):
    """One bounded preview. ``may_be_stale`` is always present.

    Filesystem or library changes after ``started_at`` can make the report
    inaccurate. This engine does not detect those changes exactly.
    ``ffmpeg_available`` is not a gate: native encoding can be disabled.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    started_at: datetime
    finished_at: datetime
    status: PreflightStatus
    policy: PreflightPolicy
    processed_count: int = Field(ge=0)
    counts: PreflightCounts
    items: list[PreflightItem]
    truncated: bool
    truncation_reason: PreflightTruncation | None = None
    caveats: list[PreflightCaveat]
