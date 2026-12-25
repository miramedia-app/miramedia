from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from miramedia.core.schemas import ResponseModel


class UpdateChannel(StrEnum):
    stable = "stable"


class UpdateInfo(ResponseModel):
    enabled: bool
    current_version: str | None
    latest_version: str | None
    update_available: bool
    release_url: str | None
    release_notes: str | None
    published_at: datetime | None
    last_checked_at: datetime | None
    # The last check that found a release. Memory only, so a restart clears it.
    last_success_at: datetime | None
    repo: str


class VersionInfo(ResponseModel):
    version: str | None
    image: str | None
    base_path: str | None
