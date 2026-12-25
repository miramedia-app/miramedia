from __future__ import annotations

import re

from pydantic import Field, field_validator, model_validator

from miramedia.settings_base import SettingsSection

_PRESETS = frozenset(
    {
        "ultrafast",
        "superfast",
        "veryfast",
        "faster",
        "fast",
        "medium",
        "slow",
        "slower",
        "veryslow",
    }
)
_CODECS = frozenset({"h264", "h265"})


class NativeEncodeConfig(SettingsSection):
    enabled: bool = Field(
        False, description="Enable local ffmpeg encodes. This rewrites library files."
    )
    crf: int = Field(20, ge=0, le=51, description="ffmpeg CRF from 0 to 51.")
    preset: str = Field("medium", description="Allowlisted ffmpeg x264/x265 preset.")

    @field_validator("preset")
    @classmethod
    def validate_preset(cls, value: str) -> str:
        if value not in _PRESETS:
            msg = "Unsupported ffmpeg preset"
            raise ValueError(msg)
        return value


class EncodeConfig(SettingsSection):
    target_video_codec: str = Field(
        "h264", description="Target video codec: h264 or h265."
    )
    target_audio_codec: str = Field(
        "aac", description="Target audio codec: aac or copy."
    )
    target_container: str = Field(
        "mp4", description="Target container: mp4, mkv, or keep."
    )
    max_height: int = Field(
        0, description="Maximum output height; 0 keeps source resolution."
    )
    reencode_hdr: bool = Field(False, description="Allow HDR files to be re-encoded.")
    max_concurrent: int = Field(
        1, ge=1, le=8, description="Maximum concurrent encodes."
    )
    window_start: str = Field(
        "", description="Optional local schedule start time, HH:MM."
    )
    window_end: str = Field("", description="Optional local schedule end time, HH:MM.")
    scan_interval_hours: int = Field(
        24, ge=1, description="Hours between library scans."
    )
    replace_only_if_smaller: bool = Field(
        False, description="Keep the source when output is not smaller."
    )
    native: NativeEncodeConfig = Field(default_factory=NativeEncodeConfig)

    @property
    def enabled(self) -> bool:
        return self.native.enabled

    @field_validator("target_video_codec")
    @classmethod
    def validate_video_codec(cls, value: str) -> str:
        if value not in _CODECS:
            msg = "Target video codec must be h264 or h265"
            raise ValueError(msg)
        return value

    @field_validator("target_audio_codec")
    @classmethod
    def validate_audio_codec(cls, value: str) -> str:
        if value not in {"aac", "copy"}:
            msg = "Target audio codec must be aac or copy"
            raise ValueError(msg)
        return value

    @field_validator("target_container")
    @classmethod
    def validate_container(cls, value: str) -> str:
        if value not in {"mp4", "mkv", "keep"}:
            msg = "Target container must be mp4, mkv, or keep"
            raise ValueError(msg)
        return value

    @field_validator("max_height")
    @classmethod
    def validate_height(cls, value: int) -> int:
        if value not in {0, 480, 720, 1080, 2160}:
            msg = "Maximum height must be 0, 480, 720, 1080, or 2160"
            raise ValueError(msg)
        return value

    @field_validator("window_start", "window_end")
    @classmethod
    def validate_time(cls, value: str) -> str:
        if value and (not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value)):
            msg = "Time must use HH:MM from 00:00 to 23:59"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def validate_window(self) -> EncodeConfig:
        if bool(self.window_start) != bool(self.window_end):
            msg = "Set both window_start and window_end, or leave both empty"
            raise ValueError(msg)
        return self
