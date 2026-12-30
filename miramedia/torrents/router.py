import asyncio
import base64
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Coroutine
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any, cast

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from miramedia.auth.token_scopes import (
    SCOPE_DOWNLOADS_WRITE,
    SCOPE_LIBRARY_READ,
    SCOPE_LIBRARY_WRITE,
    TOKEN_SCOPE_PUBLIC,
    TOKEN_SCOPE_SESSION,
    token_scope,
)
from miramedia.auth.users import (
    SuperuserDep,
    current_active_user,
    current_superuser,
)
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import QueuedResponse
from miramedia.exceptions import (
    ConflictError,
    DownloadClientNotConfiguredError,
    NotFoundError,
)
from miramedia.imports.matching import find_candidate_media_matches
from miramedia.imports.schemas import ManualParseCandidate, ManualParseResponse
from miramedia.indexers import explanation as movie_explanation
from miramedia.indexers.catalog import ReleasePreviewChunk
from miramedia.indexers.dependencies import indexer_service_dep
from miramedia.indexers.explanation import (
    AcquisitionExplanationRequest,
    AcquisitionExplanationResponse,
    ExplanationDisconnectedError,
    ExplanationTimeoutError,
    project_explanation,
    redact_display_text,
    release_explanation_slot,
    supervise_explanation,
    try_acquire_explanation_slot,
)
from miramedia.indexers.release_filters import (
    FilterSyntaxError,
    MatchFields,
    ReleaseFilter,
    SeedFilter,
)
from miramedia.indexers.schemas import (
    IndexerQueryResult,
    IndexerQueryResultId,
    SearchStreamChunk,
)
from miramedia.indexers.scoring_observer import ScoringDecisionObserver
from miramedia.indexers.service import IndexerService
from miramedia.media_service import MediaService
from miramedia.movies.dependencies import movie_repository_dep, movie_service_dep
from miramedia.movies.schemas import Movie, MovieId
from miramedia.movies.service import MovieService
from miramedia.naming import episode_file_stem, movie_file_stem
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget
from miramedia.shows.dependencies import show_repository_dep, show_service_dep
from miramedia.shows.schemas import Show, ShowId
from miramedia.shows.service import ShowService
from miramedia.torrents.dependencies import (
    torrent_dep,
    torrent_repository_dep,
    torrent_service_dep,
)
from miramedia.torrents.evidence_store import (
    BlockSourceReport,
    blocked_sources,
    enrich_report,
)
from miramedia.torrents.inspection import (
    parse_magnet_or_torrent_file,
    parse_nzb_file,
)
from miramedia.torrents.integrity import (
    INTEGRITY_MISMATCH_DEFAULT_LIMIT,
    INTEGRITY_MISMATCH_MAX_LIMIT,
)
from miramedia.torrents.parsing import is_malware_release_title
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.recovery import check_review, keep_review_alive, reconcile_by_id
from miramedia.torrents.recovery_review import (
    AcquisitionReview,
    RecoveryExecution,
    RecoveryPreview,
    RecoveryResult,
    RecoveryReviewRequest,
    RecoveryTarget,
    prepare_title_review,
    preview,
)
from miramedia.torrents.route_orchestration import (
    execute_manual_download,
    prepare_library_override,
    resolve_variant_quality,
    safe_bulk_item_error_message,
)
from miramedia.torrents.route_orchestration import (
    map_torrent_files as orchestrate_map_torrent_files,
)
from miramedia.torrents.schemas import (
    BulkRetryImportFailure,
    BulkRetryImportRequest,
    BulkRetryImportResult,
    DryRunImportPlanItem,
    DryRunImportResult,
    IntegrityActionResult,
    ManualDownloadRequest,
    ManualMapRequest,
    ManualMapResult,
    MediaType,
    PaginatedIntegrityMismatches,
    Quality,
    RetryImportResult,
    RichTorrent,
    Torrent,
    TorrentBlockRead,
    TorrentFilesResponse,
    TorrentListParams,
    TorrentStatus,
    UnifiedDownloadRequest,
)
from miramedia.torrents.search_stream import TorrentSearchStreamOrchestrator
from miramedia.webhook_secret import require_webhook_secret

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/torrents",
    tags=["torrents"],
    dependencies=[Depends(current_active_user)],
)

# A download client has no account.
webhook_router = APIRouter(prefix="/torrents", tags=["torrents"])

_webhook_limiter = SlidingWindowLimiter(effective_budget(120), 60.0)
# A client can report the end some moments before its state shows it.
_WEBHOOK_DELAY_SECONDS = 5


@webhook_router.post("/client-finished", status_code=status.HTTP_202_ACCEPTED)
@token_scope(TOKEN_SCOPE_PUBLIC)
async def receive_client_finished(
    request: Request,
    secret: Annotated[str, Header(alias="X-MiraMedia-Secret")] = "",
) -> QueuedResponse:
    """Look for finished downloads soon. The content of the message is not used."""
    require_webhook_secret(
        request,
        _webhook_limiter,
        sent=secret,
        expected=MiraMediaConfig().torrents.webhook_secret,
    )
    from miramedia.scheduler import detect_finished_downloads_task

    await detect_finished_downloads_task.enqueue_once(_WEBHOOK_DELAY_SECONDS)
    return QueuedResponse(queued=True)


# A real .torrent metainfo file is a few KB to low-hundreds of KB even for
# large multi-file torrents. Cap uploads well above that to reject oversized
# bodies before buffering them into memory.
MAX_TORRENT_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB


# -----------------------------------------------------------------------------
# UNIFIED SEARCH & DOWNLOAD
# -----------------------------------------------------------------------------


def _release_filter(
    filter_text: Annotated[str, Query(max_length=256)] = "",
    filter_source: Annotated[str, Query(max_length=128)] = "",
    max_age_days: Annotated[int | None, Query(ge=0, le=365_000)] = None,
    min_bytes: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
    max_bytes: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
    seeders: Annotated[SeedFilter, Query()] = "any",
    match_fields: Annotated[MatchFields, Query()] = "title",
) -> ReleaseFilter | FilterSyntaxError:
    try:
        return ReleaseFilter(
            expression=filter_text,
            source=filter_source,
            max_age=max_age_days,
            min_bytes=min_bytes,
            max_bytes=max_bytes,
            seeds=seeders,
            fields=match_fields,
        )
    except FilterSyntaxError as exc:
        # EventSource does not expose HTTP error bodies. The stream sends the
        # same bounded syntax message in a separate event before closing.
        return exc


ReleaseFilterDep = Annotated[
    ReleaseFilter | FilterSyntaxError | None, Depends(_release_filter)
]


@router.get(
    "/search/stream",
    dependencies=[Depends(current_superuser)],
    response_model=None,
    responses={
        200: {
            "model": SearchStreamChunk | ReleasePreviewChunk,
            "description": "Live results and optional read-only preview events",
        }
    },
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def search_torrents_stream(
    request: Request,  # noqa: ARG001 — required by route signature
    user: SuperuserDep,
    indexer_service: indexer_service_dep,
    media_type: Annotated[MediaType, Query()],
    media_id: Annotated[uuid.UUID, Query()],
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    season_number: Annotated[int | None, Query()] = None,
    episode_number: Annotated[int | None, Query()] = None,
    query_override: Annotated[str | None, Query(max_length=500)] = None,
    quality: Annotated[list[str] | None, Query()] = None,
    codec: Annotated[list[str] | None, Query()] = None,
    search_scope: Annotated[
        uuid.UUID | None,
        Query(
            description="One random ID per search, shared by parallel episode and season requests."
        ),
    ] = None,
    local_filter: ReleaseFilterDep = None,
) -> EventSourceResponse:
    """Server-Sent Events variant of /search.

    Emits one ``SearchStreamChunk`` (event: ``results``) per indexer / native
    backend site as it completes so the UI can render results progressively
    instead of waiting for the slowest backend. Stream ends with a ``done``
    event. When the client disconnects the search task is cancelled and
    ``abort`` is set so in-flight backend workers stop publishing.
    """
    from miramedia.indexers.release_identity import ReleaseGroups

    media_obj = None
    if media_type == MediaType.show:
        media_obj = await show_service.get_show_by_id(media_id)
        is_tv = True
    else:
        media_obj = await movie_service.get_movie_by_id(media_id)
        is_tv = False

    orchestrator = TorrentSearchStreamOrchestrator(
        indexer_service=indexer_service,
        media_obj=media_obj,
        media_type=media_type,
        is_tv=is_tv,
        season_number=season_number,
        episode_number=episode_number,
        query_override=query_override,
        quality=quality,
        codec=codec,
        local_filter=local_filter if isinstance(local_filter, ReleaseFilter) else None,
        groups=ReleaseGroups.for_search(
            search_scope=search_scope,
            user_id=user.id,
            media_type=media_type.value,
            media_id=media_id,
        ),
    )

    async def event_publisher() -> AsyncGenerator[ServerSentEvent]:
        try:
            if isinstance(local_filter, FilterSyntaxError):
                yield ServerSentEvent(
                    event="invalid_filter",
                    data=json.dumps({"message": str(local_filter)}),
                )
                yield ServerSentEvent(event="done", data="{}")
                return
            async for chunk in orchestrator.stream():
                if isinstance(chunk, ReleasePreviewChunk):
                    yield ServerSentEvent(event="preview", data=chunk.model_dump_json())
                    continue
                payload = json.dumps(
                    SearchStreamChunk(
                        source=chunk.source, results=chunk.results
                    ).model_dump(mode="json")
                )
                log.debug(
                    "SSE chunk yielding: source=%s results=%d bytes=%d",
                    chunk.source,
                    len(chunk.results),
                    len(payload),
                )
                yield ServerSentEvent(event="results", data=payload)
            log.debug("SSE stream finished, sending done event")
            yield ServerSentEvent(event="done", data="{}")
        finally:
            orchestrator.abort.set()

    return EventSourceResponse(
        event_publisher(),
        headers={
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",
        },
    )


@router.get(
    "/search",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def search_torrents(
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    media_type: Annotated[MediaType, Query()],
    media_id: Annotated[uuid.UUID, Query()],
    season_number: Annotated[int | None, Query()] = None,
    episode_number: Annotated[int | None, Query()] = None,
    query_override: Annotated[str | None, Query(max_length=500)] = None,
    quality: Annotated[list[str] | None, Query()] = None,
    codec: Annotated[list[str] | None, Query()] = None,
    local_filter: ReleaseFilterDep = None,
) -> list[IndexerQueryResult]:
    """
    Unified torrent search endpoint for both shows and movies.

    ``quality`` / ``codec`` are lists of configured option *names*
    (``IndexerConfig.quality_options`` / ``codec_options``). A result is kept
    when its title matches at least one keyword of a selected option in each
    non-empty filter. Empty / omitted = no restriction for that dimension.
    """
    if isinstance(local_filter, FilterSyntaxError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(local_filter))
    if quality or codec:
        local_filter = replace(
            local_filter or ReleaseFilter(), quality=quality, codec=codec
        )
    if media_type == MediaType.show:
        if episode_number is not None and season_number is not None:
            results = await show_service.get_all_available_torrents_for_an_episode(
                season_number=season_number,
                episode_number=episode_number,
                show_id=media_id,
                search_query_override=query_override,
                local_filter=local_filter,
            )
        else:
            results = await show_service.get_all_available_torrents_for_a_season(
                season_number=season_number or 1,
                show_id=media_id,
                search_query_override=query_override,
                local_filter=local_filter,
            )
    elif media_type == MediaType.movie:
        movie = await movie_service.get_movie_by_id(media_id)
        results = await movie_service.get_all_available_torrents_for_movie(
            movie=movie, search_query_override=query_override, local_filter=local_filter
        )
    else:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Unknown media_type: {media_type}"
        )

    return results


async def _explanation_search(
    body: AcquisitionExplanationRequest,
    movie_service: MovieService,
    show_service: ShowService,
    indexer_service: IndexerService,
    observer: ScoringDecisionObserver,
) -> Coroutine[Any, Any, object]:
    """Look up the media (404 if missing) and return the unstarted work."""
    # The app 404 handler serves the SPA shell for HTTPException(404).
    # NotFoundError keeps the fixed JSON detail on API routes.
    if body.context == "movie":
        try:
            movie = await movie_service.get_movie_by_id(MovieId(body.media_id))
        except NotFoundError:
            message = "Movie not found."
            raise NotFoundError(message) from None
        if body.indexer_result_id is not None:
            return _replay_release(
                body, movie, movie_service, indexer_service, observer
            )
        return movie_service.get_all_available_torrents_for_movie(
            movie, search_query_override=body.query, observer=observer
        )
    show_id = ShowId(body.media_id)
    try:
        show = await show_service.get_show_by_id(show_id)
    except NotFoundError:
        message = "Show not found."
        raise NotFoundError(message) from None
    if body.indexer_result_id is not None:
        return _replay_release(body, show, show_service, indexer_service, observer)
    season = body.season_number or 0  # the request model requires it for shows
    if body.episode_number is None:
        return show_service.get_all_available_torrents_for_a_season(
            season, show_id, body.query, observer=observer
        )
    return show_service.get_all_available_torrents_for_an_episode(
        season, body.episode_number, show_id, body.query, observer=observer
    )


async def _replay_release[T: (Movie, Show)](
    body: AcquisitionExplanationRequest,
    media: T,
    service: MediaService[T, Any],
    indexer_service: IndexerService,
    observer: ScoringDecisionObserver,
) -> None:
    release = await indexer_service.get_result(
        IndexerQueryResultId(cast(uuid.UUID, body.indexer_result_id))
    )
    service.explain_release(media, release, observer=observer, query=body.query)


@router.post(
    "/acquisition-explanations",
    status_code=status.HTTP_200_OK,
    response_model=AcquisitionExplanationResponse,
    dependencies=[Depends(current_superuser)],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Not a session superuser"},
        404: {"description": "Movie not found. / Show not found. / Release not found."},
        429: {"description": "explanation_in_progress"},
        500: {"description": "explanation_failed"},
        504: {"description": "explanation_timeout"},
    },
)
@token_scope(TOKEN_SCOPE_SESSION)
async def explain_acquisition(
    body: AcquisitionExplanationRequest,
    request: Request,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
    indexer_service: indexer_service_dep,
    user: SuperuserDep,
) -> AcquisitionExplanationResponse | Response:
    """Explain a search, or one release that a search found. It does not download."""
    if not try_acquire_explanation_slot(user.id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="explanation_in_progress",
        )
    try:
        observer = ScoringDecisionObserver(
            max_candidates=body.max_candidates,
            max_events=body.max_events,
            display_sanitizer=redact_display_text,
        )
        search = await _explanation_search(
            body, movie_service, show_service, indexer_service, observer
        )
        started = time.perf_counter()
        await supervise_explanation(
            search,
            is_disconnected=request.is_disconnected,
            deadline_seconds=movie_explanation.EXPLANATION_DEADLINE_SECONDS,
        )
        report = observer.report()
        await enrich_report(
            observer, report, media_type=body.context, media_id=body.media_id
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return project_explanation(
            report,
            context=body.context,
            media_id=body.media_id,
            generated_at=datetime.now(UTC),
            elapsed_ms=elapsed_ms,
            from_search=body.indexer_result_id is None,
        )
    except ExplanationTimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="explanation_timeout",
        ) from None
    except ExplanationDisconnectedError:
        return Response(status_code=499)
    except (HTTPException, NotFoundError):
        raise
    except Exception as exc:  # noqa: BLE001
        # Class name only. Exception text and tracebacks can contain URLs.
        log.error(  # noqa: TRY400 — exception() would log the traceback and any URL
            "acquisition explanation failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="explanation_failed",
        ) from None
    finally:
        release_explanation_slot(user.id)


@router.post("/acquisition-recovery/preview", dependencies=[Depends(current_superuser)])
@token_scope(TOKEN_SCOPE_SESSION)
async def preview_recovery(
    body: RecoveryTarget,
    user: SuperuserDep,
    service: torrent_service_dep,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
) -> RecoveryPreview:
    """Read local facts only. No approval, queue operation or client command."""
    decision = await preview(
        body,
        user.id,
        service=service,
        movie_service=movie_service,
        show_service=show_service,
    )
    return decision.preview


@router.post("/acquisition-recovery/review", dependencies=[Depends(current_superuser)])
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def review_recovery(
    body: RecoveryReviewRequest,
    user: SuperuserDep,
    service: torrent_service_dep,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
) -> AcquisitionReview:
    decision = await preview(
        body.target,
        user.id,
        service=service,
        movie_service=movie_service,
        show_service=show_service,
    )
    item = decision.approval
    if not item or body.revision != decision.preview.revision:
        msg = "The proposed recovery changed. Preview it again."
        raise ConflictError(msg)
    await service.torrent_repository.acquisitions.prepare(item)
    return AcquisitionReview(review_id=item.id, expires_at=item.expires_at)


@router.post("/acquisition-recovery/execute", dependencies=[Depends(current_superuser)])
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def execute_recovery(
    body: RecoveryExecution,
    user: SuperuserDep,
    service: torrent_service_dep,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
) -> RecoveryResult:
    repo = service.torrent_repository
    ledger = repo.acquisitions
    review = await ledger.get(body.review_id)
    if review.principal_id != user.id or review.action not in (
        "retry_import",
        "check_client",
    ):
        msg = "This review is unavailable."
        raise ConflictError(msg)
    decision = await preview(
        body.target,
        user.id,
        service=service,
        movie_service=movie_service,
        show_service=show_service,
    )
    if decision.approval is None:
        msg = "The proposed recovery changed. Preview it again."
        raise ConflictError(msg)
    check_review(review, decision.approval, now=datetime.now(UTC))
    operation = f"{review.action}:{decision.pending or review.torrent_id}"
    await ledger.advance(review, "dispatched", operation_key=operation)
    try:
        async with keep_review_alive(review):
            if decision.pending:
                linked = await reconcile_by_id(repo.db, decision.pending)
                message = (
                    "The client job is linked."
                    if linked
                    else "The client has not confirmed this job. No new download was sent."
                )
            elif decision.torrent:
                await retry_torrent_import(
                    service, decision.torrent, show_service, movie_service
                )
                message = "Import retry complete. Check Imports for the file status."
            else:
                raise ConflictError  # noqa: TRY301
    except Exception as exc:  # noqa: BLE001 — fixed response prevents client or file details leaking
        await repo.db.rollback()
        await ledger.advance(review, "rejected")
        log.warning("Recovery did not complete (%s)", type(exc).__name__)
        msg = "Recovery did not complete. Check the current status before trying again."
        raise ConflictError(msg) from None
    await ledger.advance(review, "confirmed")
    return RecoveryResult(message=message)


@router.post(
    "/acquisition-recovery/review-title", dependencies=[Depends(current_superuser)]
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def review_flagged_download(
    body: UnifiedDownloadRequest | ManualDownloadRequest,
    user: SuperuserDep,
    service: torrent_service_dep,
    indexer_service: indexer_service_dep,
    movie_service: movie_service_dep,
    show_service: show_service_dep,
) -> AcquisitionReview:
    """Bind the existing title override prompt to one specific release and user."""
    if body.media_type == MediaType.movie:
        media = await movie_service.get_movie_by_id(MovieId(body.media_id))
        movie_service.check_library_name(body.library or media.library)
    else:
        media = await show_service.get_show_by_id(ShowId(body.media_id))
        show_service.check_library_name(body.library or media.library)
    if media.skipped:
        msg = "This title is skipped."
        raise ConflictError(msg)
    if isinstance(body, ManualDownloadRequest):
        result = await service.torrent_repository.peek_manual_result(
            body.download_token
        )
    else:
        result = await indexer_service.get_result(
            IndexerQueryResultId(body.indexer_result_id)
        )
    return await prepare_title_review(body, result, user.id, service)


@router.post(
    "/download",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def download_torrent_unified(
    body: UnifiedDownloadRequest,
    user: SuperuserDep,
    torrent_service: torrent_service_dep,
    indexer_service: indexer_service_dep,
    show_repository: show_repository_dep,
    movie_repository: movie_repository_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> RichTorrent:
    """
    Unified torrent download endpoint for both shows and movies.
    """
    indexer_result = await indexer_service.get_result(
        result_id=IndexerQueryResultId(body.indexer_result_id)
    )
    try:
        apply_reviewed_library = await prepare_library_override(
            body, indexer_result, show_service, movie_service
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    variant, quality_override = resolve_variant_quality(body)
    torrent = await torrent_service.download_and_link(
        indexer_result=indexer_result,
        media_type=body.media_type,
        media_id=body.media_id,
        variant=variant,
        quality_override=quality_override,
        show_repository=show_repository,
        movie_repository=movie_repository,
        title_override_by=user.id if body.allow_flagged_title else None,
        principal_id=user.id,
        review_id=body.review_id,
        library=body.library,
        apply_reviewed_library=apply_reviewed_library,
    )
    # Return a RichTorrent with basic context
    return RichTorrent(
        id=torrent.id,
        status=torrent.status,
        progress=torrent.progress,
        num_peers=torrent.num_peers,
        num_seeds=torrent.num_seeds,
        title=torrent.title,
        quality=torrent.quality,
        hash=torrent.hash,
        usenet=torrent.usenet,
        variant=variant,
        import_progress=await torrent_service.compute_import_progress(torrent),
    )


# -----------------------------------------------------------------------------
# MANUAL ADD
# -----------------------------------------------------------------------------


async def _read_upload(upload: UploadFile) -> bytes:
    content = await upload.read(MAX_TORRENT_UPLOAD_BYTES + 1)
    if len(content) > MAX_TORRENT_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The file is too large")
    return content


@router.post(
    "/manual/parse",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def manual_parse(
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    torrent_repository: torrent_repository_dep,
    magnet_link: Annotated[str | None, Form()] = None,
    torrent_file: Annotated[UploadFile | None, File()] = None,
    nzb_file: Annotated[UploadFile | None, File()] = None,
) -> ManualParseResponse:
    """
    Parse a magnet link, or an uploaded .torrent or .nzb file.
    Returns parsed metadata and candidate media matches.
    """
    if not magnet_link and not torrent_file and not nzb_file:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Either magnet_link, torrent_file, or nzb_file must be provided",
        )
    if nzb_file and not MiraMediaConfig().torrents.sabnzbd.enabled:
        msg = "An .nzb file needs SABnzbd. Turn it on in the settings."
        raise DownloadClientNotConfiguredError(msg)

    upload = nzb_file or torrent_file
    content = await _read_upload(upload) if upload else None
    try:
        if nzb_file and content is not None:
            magnet_uri = ""
            name, size = await asyncio.to_thread(
                parse_nzb_file, content, nzb_file.filename or ""
            )
        else:
            size = 0
            name, _info_hash, magnet_uri = parse_magnet_or_torrent_file(
                magnet_link=magnet_link,
                torrent_file_content=content,
            )
    except Exception:
        log.exception("Failed to parse manual torrent input")
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Failed to parse the file" if upload else "Failed to parse torrent input",
        ) from None

    # Build a synthetic IndexerQueryResult
    synthetic_result = IndexerQueryResult(
        title=name,
        download_url=magnet_uri,
        seeders=0,
        flags=[],
        size=size,
        usenet=nzb_file is not None,
        age=0,
        indexer="manual",
    )

    # Store for later download (DB-backed, multi-replica safe).
    # Build payload explicitly because IndexerQueryResult.download_url is
    # Field(exclude=True) and would be dropped by model_dump().
    download_token = uuid.uuid4()
    await torrent_repository.save_manual_parse_token(
        token_id=download_token,
        payload={
            "id": str(synthetic_result.id),
            "title": synthetic_result.title,
            "download_url": synthetic_result.download_url,
            "nzb": base64.b64encode(content).decode() if nzb_file and content else None,
            "seeders": synthetic_result.seeders,
            "flags": synthetic_result.flags,
            "size": synthetic_result.size,
            "usenet": synthetic_result.usenet,
            "age": synthetic_result.age,
            "score": synthetic_result.score,
            "indexer": synthetic_result.indexer,
        },
    )

    # Find candidate media matches
    shows = await show_service.get_show_match_candidates()
    movies = await movie_service.get_movie_match_candidates()
    raw_candidates = find_candidate_media_matches(name, shows, movies)

    candidates = [
        ManualParseCandidate(
            media_type=MediaType(c["media_type"]),
            media_id=c["media_id"],
            media_name=c["media_name"],
            media_year=c["media_year"],
            confidence=c["confidence"],
            breakdown=c.get("breakdown"),
        )
        for c in raw_candidates
    ]

    return ManualParseResponse(
        download_token=download_token,
        title=name,
        quality=synthetic_result.quality,
        seasons=synthetic_result.season,
        episodes=synthetic_result.episode,
        candidates=candidates,
        flagged_title=is_malware_release_title(name),
    )


@router.post(
    "/manual/download",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def manual_download(
    body: ManualDownloadRequest,
    user: SuperuserDep,
    torrent_service: torrent_service_dep,
    indexer_service: indexer_service_dep,
    show_repository: show_repository_dep,
    movie_repository: movie_repository_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> RichTorrent:
    """
    Download a previously-parsed manual torrent and link it to chosen media.
    """
    try:
        torrent, variant, _quality_override = await execute_manual_download(
            body=body,
            torrent_service=torrent_service,
            indexer_service=indexer_service,
            show_service=show_service,
            movie_service=movie_service,
            show_repository=show_repository,
            movie_repository=movie_repository,
            title_override_by=user.id if body.allow_flagged_title else None,
            principal_id=user.id,
        )
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return RichTorrent(
        id=torrent.id,
        status=torrent.status,
        progress=torrent.progress,
        num_peers=torrent.num_peers,
        num_seeds=torrent.num_seeds,
        title=torrent.title,
        quality=torrent.quality,
        hash=torrent.hash,
        usenet=torrent.usenet,
        variant=variant,
        import_progress=await torrent_service.compute_import_progress(torrent),
    )


# -----------------------------------------------------------------------------
# LIST + LITERAL ROUTES (must precede /{torrent_id} to avoid UUID-validation 422s)
# -----------------------------------------------------------------------------


@router.get("", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_LIBRARY_READ)
async def get_all_torrents(
    service: torrent_service_dep,
    response: Response,
    query: Annotated[TorrentListParams, Query()],
) -> list[RichTorrent]:
    """One page of downloads with their titles.

    ``X-Total-Count`` is the number of rows that match the filters. ``q`` matches a
    part of the release name or of the linked title. With ``live``, the page has the
    present values of the download client. ``cursor`` is the value of
    ``X-Next-Cursor`` from the page before, only for the sort ``newest``.
    """
    try:
        page, total, next_cursor = await service.get_paginated_torrents_with_context(
            offset=query.offset,
            limit=query.limit,
            cursor=query.cursor,
            live_status=query.live,
            query=query,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    response.headers["X-Total-Count"] = str(total)
    if next_cursor:
        response.headers["X-Next-Cursor"] = next_cursor
    return page


@router.get("/count", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_LIBRARY_READ)
async def get_torrent_count(repo: torrent_repository_dep) -> int:
    """Get the count of active (non-imported) torrents."""
    return await repo.get_active_torrent_count()


@router.get(
    "/integrity/mismatches",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_integrity_mismatches(
    service: torrent_service_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[
        int, Query(gt=0, le=INTEGRITY_MISMATCH_MAX_LIMIT)
    ] = INTEGRITY_MISMATCH_DEFAULT_LIMIT,
) -> PaginatedIntegrityMismatches:
    """Imported files whose integrity audit recorded a SHA1 mismatch."""
    return await service.list_integrity_mismatches(
        offset=offset,
        limit=limit,
        show_service=show_service,
        movie_service=movie_service,
    )


@router.post(
    "/integrity/{media_type}/{file_id}/rebaseline",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def rebaseline_integrity_file(
    media_type: MediaType,
    file_id: uuid.UUID,
    service: torrent_service_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> IntegrityActionResult:
    """Accept current on-disk bytes: clear error + sha1 for next audit baseline."""
    try:
        return await service.rebaseline_file(
            media_type=media_type,
            file_id=file_id,
            show_service=show_service,
            movie_service=movie_service,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post(
    "/integrity/{media_type}/{file_id}/dismiss",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def dismiss_integrity_mismatch(
    media_type: MediaType,
    file_id: uuid.UUID,
    service: torrent_service_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> IntegrityActionResult:
    """Clear the mismatch stamp only; keep sha1 so the next audit re-verifies."""
    try:
        return await service.dismiss_mismatch(
            media_type=media_type,
            file_id=file_id,
            show_service=show_service,
            movie_service=movie_service,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post(
    "/bulk-retry-import",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def bulk_retry_import(
    body: BulkRetryImportRequest,
    service: torrent_service_dep,
    repo: torrent_repository_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> BulkRetryImportResult:
    """Phase 8.2 — retry import for many torrents in one call.

    Each torrent is reset + re-imported sequentially; failures don't abort
    the batch.
    """
    from miramedia.movies.schemas import MovieId
    from miramedia.shows.schemas import ShowId

    succeeded = 0
    failed: list[BulkRetryImportFailure] = []
    distinct_torrent_ids = list(dict.fromkeys(body.torrent_ids))
    torrents_by_id = await repo.get_torrents_by_ids(distinct_torrent_ids)
    show_ctx = await repo.get_show_contexts_for_torrents(distinct_torrent_ids)
    movie_ctx = await repo.get_movie_contexts_for_torrents(distinct_torrent_ids)
    # Batch torrent/context lookups stay for validation; media rows are
    # re-fetched per item so later iterations see prior import mutations.
    for tid in distinct_torrent_ids:
        try:
            torrent = torrents_by_id.get(tid)
            if torrent is None:
                msg = f"Torrent with ID {tid} not found."
                raise NotFoundError(msg)  # noqa: TRY301 — local control flow, caught per-item below
            show = None
            movie = None
            if tid in show_ctx:
                show = await show_service.show_repository.get_show_by_id(
                    show_id=ShowId(show_ctx[tid]["show_id"])
                )
            if tid in movie_ctx:
                movie = await movie_service.movie_repository.get_movie_by_id(
                    movie_id=MovieId(movie_ctx[tid]["movie_id"])
                )
            if show is None and movie is None:
                msg = "torrent not linked to any media"
                raise ValueError(msg)  # noqa: TRY301 — local control flow, caught per-item below
            await service.reset_import_status(torrent=torrent)
            if show is not None:
                await show_service.import_show_from_torrent(torrent=torrent, show=show)
            else:
                await movie_service.import_movie_from_torrent(
                    torrent=torrent, movie=movie
                )
            succeeded += 1
        except Exception as exc:
            log.exception("Bulk retry import failed for torrent %s", tid)
            failed.append(
                BulkRetryImportFailure(
                    torrent_id=str(tid),
                    error=safe_bulk_item_error_message(exc, fallback="import failed"),
                )
            )
    return BulkRetryImportResult(succeeded=succeeded, failed=failed)


# -----------------------------------------------------------------------------
# PER-TORRENT ROUTES (must come AFTER literal routes above)
# -----------------------------------------------------------------------------


@router.post(
    "/{torrent_id}/pause",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def pause_torrent_download(
    service: torrent_service_dep,
    torrent: torrent_dep,
) -> Torrent:
    return await service.user_pause_download(torrent=torrent)


@router.post(
    "/{torrent_id}/resume",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def resume_torrent_download(
    service: torrent_service_dep,
    torrent: torrent_dep,
) -> Torrent:
    return await service.user_resume_download(torrent=torrent)


@router.get(
    "/blocks",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_torrent_blocks(repo: torrent_repository_dep) -> list[TorrentBlockRead]:
    return [
        TorrentBlockRead.model_validate(row) for row in await repo.list_blocked_hashes()
    ]


@router.get("/blocks/sources", dependencies=[Depends(current_superuser)])
@token_scope(SCOPE_LIBRARY_READ)
async def list_block_sources(repo: torrent_repository_dep) -> BlockSourceReport:
    """Count selected and rejected hashes without blaming other observations."""
    return await blocked_sources(repo.db)


@router.delete(
    "/blocks/{info_hash}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def unblock_torrent_hash(
    repo: torrent_repository_dep,
    info_hash: Annotated[str, Path(pattern=r"^[0-9a-fA-F]{40}([0-9a-fA-F]{24})?$")],
) -> None:
    """Unblock a release; it becomes eligible on a later search only."""
    await repo.remove_blocked_hash(info_hash)


@router.get("/{torrent_id}", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_LIBRARY_READ)
async def get_torrent(service: torrent_service_dep, torrent: torrent_dep) -> Torrent:
    return await service.get_torrent_by_id(torrent_id=torrent.id)


@router.delete(
    "/{torrent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def delete_torrent(
    service: torrent_service_dep,
    repo: torrent_repository_dep,
    torrent_id: uuid.UUID,
    block_hash: Annotated[bool, Query()] = False,
) -> None:
    """Idempotent: 204 even if the torrent no longer exists.

    The list endpoint used to surface ghost rows (orphan torrents that had
    lost their media context) and clicking delete on them would 404 in the
    detail dependency, leaving the UI stuck. Tolerate the missing row and
    let invalidate refetch the cleaned list.

    The download client's working copy is always wiped — library files are
    hardlinks to separate inodes so they survive. When ``block_hash`` is
    true the release is added to the deny-list so it can't be re-queued.
    """
    try:
        torrent = await repo.get_torrent_by_id(torrent_id=torrent_id)
    except NotFoundError:
        return
    if block_hash and torrent.deny_key:
        try:
            await repo.add_blocked_hash(
                torrent.deny_key, title=torrent.title, reason="user_blocked"
            )
        except Exception:
            log.exception(
                "Failed to add %s to deny-list during user delete", torrent.deny_key
            )
    await service.remove_download(torrent)


@router.post(
    "/{torrent_id}/retry",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def retry_torrent_download(
    service: torrent_service_dep,
    torrent: torrent_dep,
) -> None:
    await service.retry_download(torrent)


@router.get(
    "/{torrent_id}/files",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_torrent_files(
    service: torrent_service_dep,
    torrent: torrent_dep,
) -> TorrentFilesResponse:
    """Enumerate on-disk source files for a torrent (manual map UI)."""
    files = await service.list_source_files(torrent=torrent)

    media = None
    show = await service.get_show_of_torrent(torrent=torrent)
    if show is not None:
        from miramedia.torrents.schemas import TorrentMediaContext

        media = TorrentMediaContext(
            media_type="show",
            media_id=show.id,
            media_name=show.name,
            media_year=show.year,
            metadata_provider=show.metadata_provider,
        )
    else:
        movie = await service.get_movie_of_torrent(torrent=torrent)
        if movie is not None:
            from miramedia.torrents.schemas import TorrentMediaContext

            media = TorrentMediaContext(
                media_type="movie",
                media_id=movie.id,
                media_name=movie.name,
                media_year=movie.year,
                metadata_provider=movie.metadata_provider,
            )

    return TorrentFilesResponse(
        torrent_id=torrent.id,
        torrent_title=torrent.title,
        media=media,
        files=files,
    )


@router.post(
    "/{torrent_id}/map",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def map_torrent_files(
    body: ManualMapRequest,
    service: torrent_service_dep,  # noqa: ARG001 — required by route signature
    torrent: torrent_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    show_repository: show_repository_dep,
    movie_repository: movie_repository_dep,
) -> ManualMapResult:
    """Apply a user-supplied mapping of source files → target media."""
    return await orchestrate_map_torrent_files(
        torrent=torrent,
        body=body,
        show_service=show_service,
        movie_service=movie_service,
        show_repository=show_repository,
        movie_repository=movie_repository,
    )


@router.post(
    "/{torrent_id}/retry-import",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def retry_torrent_import(
    service: torrent_service_dep,
    torrent: torrent_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> RetryImportResult:
    """Reset per-file import status for a torrent and re-run the import."""
    show = await service.get_show_of_torrent(torrent=torrent)
    movie = await service.get_movie_of_torrent(torrent=torrent)
    if show is None and movie is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Torrent is not linked to any show or movie",
        )

    reset = await service.reset_import_status(torrent=torrent)
    if show is not None:
        await show_service.import_show_from_torrent(torrent=torrent, show=show)
    else:
        await movie_service.import_movie_from_torrent(torrent=torrent, movie=movie)

    progress = await service.compute_import_progress(torrent)
    return RetryImportResult(reset=reset, progress=progress)


@router.post(
    "/{torrent_id}/import",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
    # Operator / CLI audit endpoint — the dashboard uses
    # /retry-import + /map for its real import flows. Hidden from
    # OpenAPI to keep the generated frontend client lean.
    include_in_schema=False,
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def import_torrent_dry_run(
    service: torrent_service_dep,
    torrent: torrent_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
    dry_run: Annotated[bool, Query()] = True,
) -> DryRunImportResult:
    """Phase 8.3 — preview the import plan for a torrent without touching disk.

    Returns the per-source-file mapping the importer *would* apply (resolved
    from ``list_source_files``: parser hints, suggested target ID, computed
    on-disk target path). When ``dry_run=False``, runs the real import after
    returning the plan so callers can audit what just happened.
    """
    sources = await service.list_source_files(torrent=torrent)
    plan = []
    show = await service.get_show_of_torrent(torrent=torrent)
    movie = await service.get_movie_of_torrent(torrent=torrent)
    episode_ids = list(
        dict.fromkeys(
            src.suggested_episode_id
            for src in sources
            if src.suggested_episode_id is not None
        )
    )
    episode_lookup = (
        await show_service.show_repository.get_episodes_with_seasons(episode_ids)
        if episode_ids
        else {}
    )
    for src in sources:
        target_path = None
        if src.suggested_episode_id is not None and show is not None:
            try:
                pair = episode_lookup.get(src.suggested_episode_id)
                if pair is None:
                    target_path = None
                else:
                    season, episode = pair
                    target_path = str(
                        await asyncio.to_thread(
                            show_service.get_root_season_directory,
                            show=show,
                            season_number=season.number,
                        )
                        / episode_file_stem(
                            show,
                            season_number=season.number,
                            episode_number=episode.number,
                            quality=src.quality or Quality.unknown,
                            parts=NameParts(),
                        )
                    )
            except Exception:  # noqa: BLE001
                target_path = None
        elif src.suggested_movie_id is not None and movie is not None:
            target_path = str(
                await asyncio.to_thread(movie_service.get_movie_root_path, movie=movie)
                / movie_file_stem(movie, src.quality or Quality.unknown, NameParts())
            )

        plan.append(
            DryRunImportPlanItem(
                relative_path=src.relative_path,
                size=src.size,
                is_video=src.is_video,
                is_subtitle=src.is_subtitle,
                suggested_episode_id=(
                    str(src.suggested_episode_id) if src.suggested_episode_id else None
                ),
                suggested_movie_id=(
                    str(src.suggested_movie_id) if src.suggested_movie_id else None
                ),
                target_path=target_path,
                quality=src.quality.value
                if hasattr(src.quality, "value")
                else src.quality,
            )
        )

    if not dry_run:
        if show is not None:
            await show_service.import_show_from_torrent(torrent=torrent, show=show)
        elif movie is not None:
            await movie_service.import_movie_from_torrent(torrent=torrent, movie=movie)

    return DryRunImportResult(
        dry_run=dry_run,
        torrent_id=torrent.id,
        torrent_title=torrent.title,
        plan=plan,
    )


@router.patch(
    "/{torrent_id}/status",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def update_torrent_status(
    rep: torrent_repository_dep,
    torrent: torrent_dep,
    state: Annotated[TorrentStatus | None, Query()] = None,
) -> Torrent:
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No status value provided",
        )

    torrent.status = state
    await rep.save_torrent(torrent=torrent)
    return torrent
