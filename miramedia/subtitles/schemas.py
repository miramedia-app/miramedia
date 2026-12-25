from __future__ import annotations

from typing import Literal
from uuid import UUID

from miramedia.core.schemas import ResponseModel
from miramedia.subtitles.file_names import SubtitleName


class SubtitleFile(ResponseModel):
    language: str
    """Short code, with the region when the name has one: ``en`` or ``pt-BR``."""
    file_name: str
    forced: bool = False
    hearing_impaired: bool = False

    @classmethod
    def from_name(cls, name: SubtitleName) -> SubtitleFile:
        return cls(
            language=name.language,
            file_name=name.file_name,
            forced=name.forced,
            hearing_impaired=name.hearing_impaired,
        )


class SubtitleStatus(ResponseModel):
    media_type: str  # "movie" or "episode"
    media_id: UUID
    desired_languages: list[str]
    available_languages: list[str]
    missing_languages: list[str]


class EpisodeSubtitleStatus(ResponseModel):
    episode_id: UUID
    season_id: UUID
    season_number: int
    episode_number: int
    title: str
    downloaded: bool
    status: SubtitleStatus


class ShowSubtitleStatus(ResponseModel):
    show_id: UUID
    desired_languages: list[str]
    episodes: list[EpisodeSubtitleStatus]


class SubtitleSearchResponse(ResponseModel):
    downloaded: list[str]
    count: int


class SubtitleScanResult(ResponseModel):
    status: Literal["scan queued"] = "scan queued"
