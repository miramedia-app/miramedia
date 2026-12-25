"""Superuser-only read routes for the release feeds."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from miramedia.auth.token_scopes import SCOPE_OPS_READ, token_scope
from miramedia.auth.users import current_superuser
from miramedia.config import MiraMediaConfig
from miramedia.database import DbSessionDependency
from miramedia.exceptions import NotFoundError
from miramedia.feeds.repository import FeedRepository
from miramedia.feeds.schemas import (
    FeedAccuracy,
    FeedDecision,
    FeedOverview,
    FeedSourceRead,
    PaginatedFeedItems,
)
from miramedia.indexers.explanation import (
    AcquisitionExplanationResponse,
    project_explanation,
    redact_display_text,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring_observer import (
    HARD_MAX_EVENTS,
    ScoringDecisionObserver,
)
from miramedia.movies.dependencies import movie_service_dep
from miramedia.movies.schemas import MovieId
from miramedia.shows.dependencies import show_service_dep
from miramedia.shows.schemas import ShowId

router = APIRouter(
    prefix="/feeds", tags=["feeds"], dependencies=[Depends(current_superuser)]
)


@router.get("", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_feed_overview(db: DbSessionDependency) -> FeedOverview:
    """The sources with their health, and the results of the last 14 days."""
    misc = MiraMediaConfig().misc
    repository = FeedRepository(db)
    matched, downloaded, lead = await repository.accuracy()
    return FeedOverview(
        enabled=misc.release_feeds_enabled,
        start_downloads=misc.release_feeds_start_downloads,
        poll_interval_minutes=misc.release_feeds_poll_interval_minutes,
        sources=[
            FeedSourceRead.model_validate(source)
            for source in await repository.list_sources()
        ],
        decisions=await repository.count_decisions(),
        accuracy=FeedAccuracy(
            matched_titles=matched,
            downloaded_titles=downloaded,
            average_lead_minutes=lead,
        ),
    )


@router.get("/items", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def list_feed_items(
    db: DbSessionDependency,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
    decision: Annotated[FeedDecision | None, Query()] = None,
    source_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200, pattern=r"^[^\x00]*$")] = None,
) -> PaginatedFeedItems:
    items, total = await FeedRepository(db).list_items(
        decision=decision, source_id=source_id, query=q, offset=offset, limit=limit
    )
    return PaginatedFeedItems(items=items, total=total, offset=offset, limit=limit)


@router.get(
    "/items/{item_id}/explanation",
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "No such item, or no matched title."}},
)
@token_scope(SCOPE_OPS_READ)
async def explain_feed_item(
    item_id: UUID,
    db: DbSessionDependency,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
) -> AcquisitionExplanationResponse:
    """Score the stored facts of one release again, with the rules of today.

    The report has the form of Diagnose. It sends no request to an indexer. The
    feed does not store the indexer flags, so a flag rule never matches here.
    """
    item = await FeedRepository(db).get_item(item_id)
    if item is None or item.bound_media_id is None:
        msg = "This feed item has no matched title"
        raise NotFoundError(msg)
    release = IndexerQueryResult(
        title=item.title,
        download_url="",
        seeders=item.seeders,
        flags=[],
        size=item.size,
        usenet=item.usenet,
        age=item.age,
        indexer=item.indexer,
    )
    observer = ScoringDecisionObserver(
        max_candidates=1,
        max_events=HARD_MAX_EVENTS,
        display_sanitizer=redact_display_text,
    )
    if item.bound_media_type == "show":
        show = await show_service.get_show_by_id(ShowId(item.bound_media_id))
        show_service.explain_release(show, release, observer=observer)
    else:
        movie = await movie_service.get_movie_by_id(MovieId(item.bound_media_id))
        movie_service.explain_release(movie, release, observer=observer)
    return project_explanation(
        observer.report(),
        context="show" if item.bound_media_type == "show" else "movie",
        media_id=item.bound_media_id,
        generated_at=datetime.now(UTC),
        elapsed_ms=0,
        from_search=False,
    )
