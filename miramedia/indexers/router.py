from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from miramedia.auth.token_scopes import (
    SCOPE_SETTINGS_WRITE,
    token_scope,
)
from miramedia.auth.users import current_superuser
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency, release_session_before_external_io
from miramedia.indexers.contracts import Operation
from miramedia.indexers.dependencies import indexer_repository_dep
from miramedia.indexers.mirror_state import MirrorRuleError
from miramedia.indexers.mirrors import mirror_health
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import (
    IndexerSiteCreate,
    IndexerSiteId,
    IndexerSiteRead,
    IndexerSiteTestResult,
    IndexerSiteUpdate,
    MirrorHealthRead,
    mask_indexer_site_read,
    public_site_url,
    strip_indexer_api_key_sentinel,
)
from miramedia.indexers.scoring import preview_score
from miramedia.indexers.site_test import run_site_test
from miramedia.settings.validation import SECRET_MASK

log = logging.getLogger(__name__)


router = APIRouter(
    prefix="/indexers",
    tags=["indexers"],
    dependencies=[Depends(current_superuser)],
)


@router.get("/sites")
@token_scope(SCOPE_SETTINGS_WRITE)
async def list_indexer_sites(
    repo: indexer_repository_dep,
) -> list[IndexerSiteRead]:
    """List all configured indexer sites."""
    from miramedia.indexers.health import attach_health

    sites = await repo.get_all_sites()
    await attach_health(repo.db, sites)
    return [mask_indexer_site_read(site) for site in sites]


@router.post("/sites", status_code=status.HTTP_201_CREATED)
@token_scope(SCOPE_SETTINGS_WRITE)
async def create_indexer_site(
    data: IndexerSiteCreate,
    repo: indexer_repository_dep,
) -> IndexerSiteRead:
    """Add a new custom indexer site."""
    create_data = data
    if data.api_key == SECRET_MASK:
        create_data = data.model_copy(update={"api_key": ""})
    return mask_indexer_site_read(await repo.create_site(create_data))


@router.get("/sites/{site_id}")
@token_scope(SCOPE_SETTINGS_WRITE)
async def get_indexer_site(
    site_id: IndexerSiteId,
    repo: indexer_repository_dep,
) -> IndexerSiteRead:
    """Get details of a specific indexer site."""
    try:
        return mask_indexer_site_read(await repo.get_site(site_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Site not found"
        ) from None


@router.put("/sites/{site_id}")
@token_scope(SCOPE_SETTINGS_WRITE)
async def update_indexer_site(
    site_id: IndexerSiteId,
    data: IndexerSiteUpdate,
    repo: indexer_repository_dep,
) -> IndexerSiteRead:
    """Update an indexer site configuration."""
    try:
        return mask_indexer_site_read(
            await repo.update_site(site_id, strip_indexer_api_key_sentinel(data))
        )
    except MirrorRuleError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Site not found"
        ) from None


class IndexerBaselineReview(BaseModel):
    operation: Operation
    review_id: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/sites/{site_id}/health/review", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_SETTINGS_WRITE)
async def review_indexer_baseline(
    site_id: IndexerSiteId, data: IndexerBaselineReview, db: DbSessionDependency
) -> None:
    """Accept only a verified parser revision that the administrator just reviewed."""
    from miramedia.indexers.health import accept_baseline

    if not await accept_baseline(db, site_id, data.operation, data.review_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The check changed. Refresh the site list and review it again.",
        )


@router.get("/sites/{site_id}/mirrors/health")
@token_scope(SCOPE_SETTINGS_WRITE)
async def get_mirror_health(
    site_id: IndexerSiteId,
    repo: indexer_repository_dep,
) -> list[MirrorHealthRead]:
    """Search results of each mirror since this API process started."""
    try:
        site = await repo.get_site(site_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Site not found"
        ) from None
    result = []
    for mirror in site.mirrors:
        health = mirror_health.get(site.name, mirror.url.rstrip("/"))
        result.append(
            MirrorHealthRead(
                url=public_site_url(mirror.url),
                consecutive_failures=health.consecutive_failures,
                last_success_at=health.last_success_at,
                last_failure_at=health.last_failure_at,
                demoted=health.demoted,
            )
        )
    return result


@router.delete("/sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_SETTINGS_WRITE)
async def delete_indexer_site(
    site_id: IndexerSiteId,
    repo: indexer_repository_dep,
) -> None:
    """Delete a custom indexer site. Preloaded sites cannot be deleted."""
    try:
        site = await repo.get_site(site_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Site not found"
        ) from None

    if site.is_preloaded:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Preloaded sites cannot be deleted. Disable them instead.",
        )
    await repo.delete_site(site_id)


class ScoringPreviewRequest(BaseModel):
    title: str = Field(min_length=1)
    flags: list[str] = []
    seeders: int = 1
    age_days: int = 0


class ScoringPreviewBreakdownEntry(ResponseModel):
    rule: str
    matched: bool
    delta: int
    reason: str


class ScoringPreviewResponse(ResponseModel):
    total: int
    breakdown: list[ScoringPreviewBreakdownEntry]


@router.post("/scoring/preview")
@token_scope(SCOPE_SETTINGS_WRITE)
def scoring_preview(body: ScoringPreviewRequest) -> ScoringPreviewResponse:
    """Walk every configured scoring rule against a synthetic torrent and report deltas.

    Lets users tune scoring rules without needing live indexer results.
    """
    result = preview_score(
        body.title,
        flags=body.flags,
        seeders=body.seeders,
        age_days=body.age_days,
    )
    return ScoringPreviewResponse(
        total=result["total"],
        breakdown=[
            ScoringPreviewBreakdownEntry(**entry) for entry in result["breakdown"]
        ],
    )


@router.get("/sites/{site_id}/test/stream")
@token_scope(SCOPE_SETTINGS_WRITE)
async def test_indexer_site_stream(
    site_id: IndexerSiteId, db: DbSessionDependency
) -> EventSourceResponse:
    """Stream one read-only test. Release the database connection before network I/O."""
    await release_session_before_external_io(db)
    main_loop = asyncio.get_running_loop()
    progress_queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    DONE = object()  # noqa: N806 — module-style sentinel local to closure

    def _safe_put(item: object) -> None:
        # Drop-oldest if the client stalls: status messages are advisory, so
        # losing an intermediate phase never corrupts the terminal result.
        try:
            progress_queue.put_nowait(item)
        except asyncio.QueueFull:
            try:
                progress_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                progress_queue.put_nowait(item)
            except asyncio.QueueFull:
                pass

    def progress(msg: str) -> None:
        main_loop.call_soon_threadsafe(_safe_put, ("status", msg))

    async def _run() -> None:
        from miramedia.database import background_session

        try:
            async with background_session() as db:
                repo = IndexerRepository(db)
                try:
                    site = await repo.get_site(site_id)
                except ValueError:
                    _safe_put(
                        (
                            "result",
                            IndexerSiteTestResult(
                                success=False, message="Site not found"
                            ).model_dump_json(),
                        )
                    )
                    return
                await release_session_before_external_io(db)
                result = await run_site_test(site, site_id, repo, progress)
            _safe_put(("result", result.model_dump_json()))
        except Exception as exc:  # noqa: BLE001
            log.warning("SSE indexer test failed (%s)", type(exc).__name__)
            _safe_put(
                (
                    "result",
                    IndexerSiteTestResult(
                        success=False, message="Unexpected error — see server logs"
                    ).model_dump_json(),
                )
            )
        finally:
            _safe_put(DONE)

    async def event_publisher() -> AsyncGenerator[ServerSentEvent]:
        task = asyncio.create_task(_run())
        try:
            while True:
                item = await progress_queue.get()
                if item is DONE:
                    yield ServerSentEvent(event="done", data="{}")
                    return
                kind, data = item
                if kind == "status":
                    yield ServerSentEvent(
                        event="status", data=json.dumps({"message": data})
                    )
                else:  # "result"
                    yield ServerSentEvent(event="result", data=data)
        finally:
            # Revoke the lease on disconnect. A late worker cannot publish.
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return EventSourceResponse(
        event_publisher(),
        headers={"X-Accel-Buffering": "no", "Content-Encoding": "identity"},
    )
