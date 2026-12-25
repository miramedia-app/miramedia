"""Shared Pydantic bases and shared response bodies for API schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ResponseModel(BaseModel):
    """Base for response bodies.

    FastAPI always sends every field of a response, defaults included, so the
    OpenAPI schema lists them as required. Generated frontend types then know
    the fields are present (no ``?:``).
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class MediaAddQueued(ResponseModel):
    """Answer to an add request for a title that is not tracked yet.

    The title is added by a background task; it appears in the library list
    when the task finishes.
    """

    status: Literal["queued"] = "queued"
    external_id: str


class MediaLibrary(ResponseModel):
    """A configured library, without its path on the server."""

    name: str


class LibraryMoveResult(ResponseModel):
    """Result of moving a title's directory to another library."""

    moved: int
    skipped: bool = False
    reason: str | None = None
    errors: list[str] = Field(default_factory=list)
    old_root: str | None = None
    new_root: str | None = None
    library_changed: bool = False


# Health payloads keep their historic shape: a section only carries the keys
# that apply to its state. The routes serialize with ``exclude_unset``, so the
# optional fields below are optional in OpenAPI too (plain BaseModel).


class HealthCheck(ResponseModel):
    ok: bool


class HealthSummary(ResponseModel):
    """Anonymous liveness: overall status plus per-section ``ok`` flags."""

    status: str
    db: HealthCheck
    alembic: HealthCheck
    cache: HealthCheck


class HealthPool(BaseModel):
    size: int | None = None
    checked_out: int | None = None
    overflow: int | None = None
    error: str | None = None


class HealthDatabase(BaseModel):
    ok: bool
    error: str | None = None
    pools: dict[str, HealthPool] | None = None


class HealthAlembic(BaseModel):
    ok: bool
    error: str | None = None
    expected_head: str | None = None
    current_revision: str | None = None


class HealthMetadataCache(BaseModel):
    sum_hits: int
    sum_misses: int
    hit_rate: float
    cache_count: int
    per_cache: dict[str, dict[str, int | float]]


class HealthCache(BaseModel):
    ok: bool
    error: str | None = None
    metadata: HealthMetadataCache | None = None


class HealthDetails(BaseModel):
    """Full health diagnostics (superuser)."""

    status: str
    version: str
    message: str
    db: HealthDatabase
    alembic: HealthAlembic
    cache: HealthCache


class QueuedResponse(ResponseModel):
    queued: bool
