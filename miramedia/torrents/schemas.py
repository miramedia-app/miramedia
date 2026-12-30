import typing
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, IntEnum, StrEnum
from typing import Annotated, Literal, Self, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from miramedia.core.schemas import ResponseModel
from miramedia.file_status import ImportOutcome

if typing.TYPE_CHECKING:
    from miramedia.torrents.recovery_models import AcquisitionAttempt

TorrentId = typing.NewType("TorrentId", uuid.UUID)

T = TypeVar("T")


class Quality(IntEnum):
    # IntEnum so Pydantic v2 accepts string query params like "?quality=3"
    # (Enum would reject the string form and only accept the int 3).
    uhd = 1
    fullhd = 2
    hd = 3
    sd = 4
    unknown = 5


class TorrentBlockRead(ResponseModel):
    """One deny-listed release."""

    model_config = ConfigDict(from_attributes=True)

    info_hash: str
    title: str | None
    reason: str
    blocked_at: datetime


class TorrentStatus(Enum):
    finished = 1
    downloading = 2
    paused = 3
    error = 4
    unknown = 5


class ImportProgress(ResponseModel):
    """Aggregate import status across files linked to a torrent."""

    total: int = 0
    imported: int = 0
    failed: int = 0
    ambiguous: int = 0
    pending: int = 0
    last_error: str | None = None
    last_attempt_at: datetime | None = None

    @property
    def all_imported(self) -> bool:
        return self.total > 0 and self.imported == self.total


class Torrent(ResponseModel):
    model_config = ConfigDict(from_attributes=True)

    id: TorrentId = Field(default_factory=lambda: TorrentId(uuid.uuid4()))
    status: TorrentStatus
    progress: float = 0.0
    num_peers: int = 0
    num_seeds: int = 0
    download_speed: int = 0
    title: str
    quality: Quality
    # Client job identity: BitTorrent info-hash (40 hex) or SABnzbd nzo_id (opaque).
    hash: str
    usenet: bool = False
    # Deny-list key of a Usenet release, from its title and size.
    release_key: str | None = None

    @property
    def deny_key(self) -> str | None:
        """The value that identifies this release in the deny-list."""
        return self.release_key if self.usenet else self.hash

    @model_validator(mode="after")
    def _validate_client_identity(self) -> Self:
        if self.usenet:
            if not self.hash or not self.hash.strip():
                msg = "Usenet downloads require a non-empty SABnzbd job id"
                raise ValueError(msg)
        elif len(self.hash) != 40:
            msg = "Torrent info-hash must be exactly 40 characters"
            raise ValueError(msg)
        return self


@dataclass(frozen=True)
class TorrentClientAddResult:
    """Internal: download-client add/reuse outcome (not exposed in API JSON)."""

    torrent: Torrent
    created_in_client: bool


@dataclass(frozen=True)
class SaveTorrentOutcome:
    """Internal: persistence outcome for a torrent upsert."""

    torrent: Torrent
    inserted: bool


@dataclass(frozen=True)
class TorrentAcquisition:
    """Internal: resources owned by one download_and_link attempt."""

    torrent: Torrent
    owns_client_resource: bool
    owns_db_row: bool
    attempt: "AcquisitionAttempt | None" = None


HashConflictMode = Literal["merge", "preserve"]


class TorrentMediaContext(ResponseModel):
    """Media context for a torrent — either a show or a movie."""

    media_type: str  # "show" or "movie"
    media_id: uuid.UUID
    media_name: str
    media_year: int | None = None
    metadata_provider: str = ""
    # TV-specific
    seasons: list[int] | None = None
    episodes: list[int] | None = None


class RichTorrent(ResponseModel):
    """A torrent with live download status and associated media context."""

    model_config = ConfigDict(from_attributes=True)

    id: TorrentId = Field(default_factory=lambda: TorrentId(uuid.uuid4()))
    status: TorrentStatus
    progress: float = 0.0
    num_peers: int = 0
    num_seeds: int = 0
    download_speed: int = 0
    title: str
    quality: Quality
    hash: str
    usenet: bool = False
    variant: str = ""
    media: TorrentMediaContext | None = None
    import_progress: ImportProgress = Field(default_factory=ImportProgress)


class MediaType(StrEnum):
    show = "show"
    movie = "movie"


class TorrentSort(StrEnum):
    newest = "newest"
    title = "title"
    title_desc = "-title"
    media = "media"
    media_desc = "-media"


class TorrentListQuery(BaseModel):
    """Which rows of the list to return, and their order. An empty filter matches all."""

    q: str | None = Field(default=None, max_length=200, pattern=r"^[^\x00]*$")
    # A query string has text, and this enum has numbers.
    status: list[
        Annotated[
            TorrentStatus,
            BeforeValidator(lambda v: int(v) if isinstance(v, str) else v),
        ]
    ] = Field(default_factory=list)
    quality: list[Quality] = Field(default_factory=list)
    media_type: MediaType | None = None
    sort: TorrentSort = TorrentSort.newest


class TorrentListParams(TorrentListQuery):
    """The query string of the list route."""

    limit: int = Field(default=50, gt=0, le=500)
    offset: int = Field(default=0, ge=0)
    cursor: str | None = None
    live: bool = True


# --- Unified download types ---


class UnifiedSearchRequest(BaseModel):
    """Query parameters for the unified torrent search endpoint."""

    media_type: MediaType
    media_id: uuid.UUID
    season_number: int | None = None
    episode_number: int | None = None
    query_override: str | None = None


class UnifiedDownloadRequest(BaseModel):
    """Body for the unified torrent download endpoint."""

    indexer_result_id: uuid.UUID
    media_type: MediaType
    media_id: uuid.UUID
    variant: str = ""
    quality_override: Quality | None = None
    # If set, the linked show/movie's library will be reassigned before linking
    # so the resulting files land under the chosen library path.
    library: str | None = None
    # The superuser confirmed a release name that looks like an executable file.
    allow_flagged_title: bool = False
    review_id: uuid.UUID | None = None


# --- Manual add types ---


class ManualDownloadRequest(BaseModel):
    """Body for downloading a manually-parsed torrent."""

    download_token: uuid.UUID
    media_type: MediaType
    media_id: uuid.UUID
    variant: str = ""
    quality_override: Quality | None = None
    library: str | None = None
    # The superuser confirmed a release name that looks like an executable file.
    allow_flagged_title: bool = False
    review_id: uuid.UUID | None = None


# --- Torrent history ---


class TorrentHistoryOutcome(StrEnum):
    """Lifecycle state of a downloaded torrent in ``torrent_history``."""

    downloaded = "downloaded"  # grabbed, not yet imported
    imported = "imported"  # successfully imported into the library
    failed = "failed"  # import attempted but did not fully succeed
    removed = "removed"  # torrent removed before a successful import


# --- Import status views ---


class ImportFileDetail(ResponseModel):
    """Per-file detail inside an import-status entry."""

    media_label: str
    variant: str = ""
    quality: Quality
    import_status: ImportOutcome
    import_error: str | None = None
    last_attempt_at: datetime | None = None
    imported_at: datetime | None = None
    attempt_count: int = 0


class ImportStatusEntry(ResponseModel):
    """One torrent + its aggregate + per-file breakdown."""

    torrent_id: TorrentId
    torrent_title: str
    torrent_status: TorrentStatus
    source_dir: str = ""
    media: TorrentMediaContext | None = None
    progress: ImportProgress
    files: list[ImportFileDetail]


# --- Manual file mapping ---


class TorrentSourceFile(ResponseModel):
    """A file present on disk inside a torrent's download directory."""

    relative_path: str
    size: int
    is_video: bool
    is_subtitle: bool
    seasons: list[int] = Field(default_factory=list)
    episodes: list[int] = Field(default_factory=list)
    quality: Quality = Quality.unknown
    suggested_episode_id: uuid.UUID | None = None
    suggested_movie_id: uuid.UUID | None = None


class TorrentFilesResponse(ResponseModel):
    """List of source files plus the torrent's media context."""

    torrent_id: TorrentId
    torrent_title: str
    media: TorrentMediaContext | None = None
    files: list[TorrentSourceFile]


class ManualMapTargetType(StrEnum):
    episode = "episode"
    movie = "movie"
    skip = "skip"


class ManualMapItem(BaseModel):
    relative_path: str
    target_type: ManualMapTargetType
    episode_id: uuid.UUID | None = None
    movie_id: uuid.UUID | None = None
    variant: str = ""
    quality_override: Quality | None = None


class ManualMapRequest(BaseModel):
    items: list[ManualMapItem]


class ManualMapResult(ResponseModel):
    mapped: int
    skipped: int
    failed: int
    errors: list[str] = Field(default_factory=list)


# --- Bulk / single retry-import + dry-run plan ---


class BulkRetryImportRequest(BaseModel):
    """IDs of torrents whose per-file import status should be reset + re-run."""

    torrent_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class BulkRetryImportFailure(ResponseModel):
    torrent_id: str
    error: str


class BulkRetryImportResult(ResponseModel):
    succeeded: int = 0
    failed: list[BulkRetryImportFailure] = Field(default_factory=list)


class RetryImportResult(ResponseModel):
    reset: int
    progress: ImportProgress


class DryRunImportPlanItem(BaseModel):
    relative_path: str
    size: int
    is_video: bool
    is_subtitle: bool
    suggested_episode_id: str | None = None
    suggested_movie_id: str | None = None
    target_path: str | None = None
    quality: int | str | None = None


class DryRunImportResult(BaseModel):
    dry_run: bool
    torrent_id: TorrentId
    torrent_title: str
    plan: list[DryRunImportPlanItem]


# --- Integrity mismatch (SHA1 audit) ---


class IntegrityMismatch(ResponseModel):
    """An imported file whose on-disk SHA1 no longer matches the stored hash."""

    file_id: uuid.UUID
    media_type: typing.Literal["show", "movie"]
    media_title: str
    episode: str | None  # "S03E07" for shows, None for movies
    path: str | None
    quality: Quality
    variant_tag: str
    import_error: str
    detected_at: datetime | None  # last_attempt_at or None


class PaginatedIntegrityMismatches(ResponseModel):
    """Bounded page of integrity-mismatch rows (shows first, then movies)."""

    items: list[IntegrityMismatch]
    total: int
    offset: int
    limit: int
    next_offset: int | None = None


class IntegrityActionResult(ResponseModel):
    ok: bool = True
