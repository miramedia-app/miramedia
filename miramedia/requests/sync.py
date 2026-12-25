"""Bidirectional reconciliation between MiraMedia and Seerr.

``pull`` mirrors every Seerr request into the ``media_request`` table so the
existing read paths, scheduler and frontend treat Seerr-origin requests
exactly like native ones. ``push`` forwards native-origin requests up to
Seerr so the two stay in agreement.

The DB mirror is the single source of truth for reads; Seerr is the source
of truth for the status/availability of Seerr-origin rows.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace

import httpx2
from cachetools import TTLCache

from miramedia.advisory_locks import SEERR_PUSH_LOCK_KEY
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.media_mutation_lock import advisory_lock
from miramedia.requests.backends.seerr import (
    SEERR_MEDIA_AVAILABLE,
    SEERR_MEDIA_PARTIALLY_AVAILABLE,
    SEERR_REQ_APPROVED,
    SEERR_REQ_DECLINED,
    ResolvedTitleMetadata,
    SeerrClient,
    SeerrRequest,
    is_seerr_fallback_title,
    seerr_fallback_title,
)
from miramedia.requests.models import SeerrActionKind
from miramedia.requests.notices import tell_requester
from miramedia.requests.repository import (
    ClaimedSeerrAction,
    RequestRepository,
)
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)

log = logging.getLogger(__name__)

MetadataPassCache = dict[tuple[str, int], ResolvedTitleMetadata]
TvSeasonAvailabilityPassCache = dict[int, dict[int, int] | None]


def _valid_seerr_tmdb_id(tmdb_id: int | None) -> int | None:
    if tmdb_id is None or isinstance(tmdb_id, bool):
        return None
    if not isinstance(tmdb_id, int) or tmdb_id <= 0:
        return None
    return tmdb_id


def _requested_seasons_satisfied(req: SeerrRequest) -> bool:
    requested = {
        s for s in req.seasons if isinstance(s, int) and not isinstance(s, bool)
    }
    if not requested:
        return False
    for season_number in requested:
        status = req.season_availability.get(season_number)
        if status != SEERR_MEDIA_AVAILABLE:
            return False
    return True


def _needs_tv_season_detail_lookup(req: SeerrRequest) -> bool:
    if req.media_type != "tv" or not req.seasons:
        return False
    if req.media_status != SEERR_MEDIA_PARTIALLY_AVAILABLE:
        return False
    if _valid_seerr_tmdb_id(req.tmdb_id) is None:
        return False
    if _requested_seasons_satisfied(req):
        return False
    requested = {
        s for s in req.seasons if isinstance(s, int) and not isinstance(s, bool)
    }
    for season_number in requested:
        if season_number not in req.season_availability:
            return True
    return False


def map_seerr_status(req: SeerrRequest) -> RequestStatus:
    if req.media_status == SEERR_MEDIA_AVAILABLE:
        return RequestStatus.downloaded
    if req.media_status == SEERR_MEDIA_PARTIALLY_AVAILABLE:
        if req.media_type == "movie" or not req.seasons:
            return RequestStatus.downloaded
        if _requested_seasons_satisfied(req):
            return RequestStatus.downloaded
    if req.request_status == SEERR_REQ_DECLINED:
        return RequestStatus.rejected
    if req.request_status == SEERR_REQ_APPROVED:
        return RequestStatus.approved
    return RequestStatus.pending


def _seerr_media_type_key(media_type: MediaType) -> str:
    return "movie" if media_type == MediaType.movie else "tv"


def _identity_matches(
    existing: MediaRequest | None,
    sr_media_type: str,
    tmdb_id: int,
) -> bool:
    if existing is None or existing.tmdb_id != tmdb_id:
        return False
    return _seerr_media_type_key(existing.media_type) == sr_media_type


def _local_metadata_complete(
    existing: MediaRequest | None,
    sr_media_type: str,
    tmdb_id: int,
) -> bool:
    if not _identity_matches(existing, sr_media_type, tmdb_id):
        return False
    if not existing.imdb_id:
        return False
    return not is_seerr_fallback_title(sr_media_type, tmdb_id, existing.title)


def _preserve_known_title_on_failed_lookup(
    existing: MediaRequest | None,
    sr_media_type: str,
    tmdb_id: int,
) -> bool:
    if not _identity_matches(existing, sr_media_type, tmdb_id):
        return False
    return not is_seerr_fallback_title(sr_media_type, tmdb_id, existing.title)


async def resolve_tmdb(
    repository: RequestRepository,
    client: SeerrClient,
    row: MediaRequest,
) -> int | None:
    """Best-effort TMDB id for a request, cached on the row.

    Order: cached ``tmdb_id`` -> native TMDB provider_id -> IMDb id resolved
    through Seerr's own TMDB proxy (no separate API key). On success the id
    is persisted so the lookup happens at most once per request.
    """
    from miramedia.database import release_session_before_external_io

    if row.tmdb_id is not None:
        return row.tmdb_id

    if row.metadata_provider == "tmdb" and row.external_id.isdigit():
        tmdb_id = int(row.external_id)
        await repository.update_request(row.id, tmdb_id=tmdb_id)
        return tmdb_id

    imdb_id = row.imdb_id or (
        row.external_id if row.external_id.startswith("tt") else None
    )
    if imdb_id:
        # Release session before async Seerr HTTP so the asyncpg conn
        # doesn't sit idle-in-TX through provider latency. (The HTTP
        # itself is non-blocking via httpx2.AsyncClient.)
        await release_session_before_external_io(repository.db)
        found = await client.find_tmdb_by_imdb(imdb_id)
        if found is not None:
            tmdb_id, _media_type = found
            await repository.update_request(row.id, tmdb_id=tmdb_id)
            return tmdb_id
    return None


# Each check is one request to Seerr. The next pull continues.
_MAX_GONE_CHECKS = 50

# A provider can rename a title. Each known title is looked up again one time a
# day, a few in each pull. After a restart the check starts again.
_MAX_TITLE_CHECKS = 10
_CHECKED_TITLES: TTLCache = TTLCache(maxsize=10_000, ttl=24 * 60 * 60)


async def _dispatch_seerr_action(
    client: SeerrClient, action: ClaimedSeerrAction
) -> None:
    if action.kind == SeerrActionKind.approve:
        if action.seerr_request_id is None:
            msg = "approve action missing seerr_request_id"
            raise ValueError(msg)
        await client.approve(action.seerr_request_id)
        return
    if action.kind == SeerrActionKind.decline:
        if action.seerr_request_id is None:
            msg = "decline action missing seerr_request_id"
            raise ValueError(msg)
        await client.decline(action.seerr_request_id)
        return
    if action.kind == SeerrActionKind.delete:
        if action.seerr_request_id is None:
            msg = "delete action missing seerr_request_id"
            raise ValueError(msg)
        await client.delete_request(action.seerr_request_id)
        return
    if action.kind == SeerrActionKind.mark_available:
        if action.seerr_media_id is None:
            msg = "mark_available action missing seerr_media_id"
            raise ValueError(msg)
        await client.mark_media_available(action.seerr_media_id)
        return
    msg = f"unsupported Seerr action kind: {action.kind}"
    raise ValueError(msg)


async def replay_pending_seerr_actions(
    repository: RequestRepository,
    client: SeerrClient,
    *,
    limit: int = 10,
    seerr_request_id: int | None = None,
) -> int:
    """Claim, send, and acknowledge durable outbound Seerr actions."""
    from miramedia.database import release_session_before_external_io
    from miramedia.requests.repository import SEERR_ACTION_RETRY_BASE_SECONDS

    async def postpone(action: ClaimedSeerrAction) -> None:
        delay = min(SEERR_ACTION_RETRY_BASE_SECONDS * action.attempt_count, 3600)
        await repository.schedule_seerr_action_retry(
            action.id, action.claim_token, retry_after_seconds=delay
        )

    sent = 0
    for _ in range(limit):
        claimed = await repository.claim_next_seerr_actions(
            limit=1, seerr_request_id=seerr_request_id
        )
        if not claimed:
            break
        action = claimed[0]
        await release_session_before_external_io(repository.db)
        if not await repository.verify_seerr_action_claim(
            action.id, action.claim_token
        ):
            continue
        # The check opened a new transaction.
        await release_session_before_external_io(repository.db)
        try:
            await _dispatch_seerr_action(client, action)
        except httpx2.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 404 and action.kind in (
                SeerrActionKind.approve,
                SeerrActionKind.decline,
            ):
                await postpone(action)
                continue
            if status == 404 and action.kind == SeerrActionKind.mark_available:
                if await repository.acknowledge_seerr_action(
                    action.id, action.claim_token, http_succeeded=True
                ):
                    sent += 1
                continue
            await postpone(action)
            continue
        except httpx2.HTTPError:
            await postpone(action)
            continue
        if await repository.acknowledge_seerr_action(
            action.id, action.claim_token, http_succeeded=True
        ):
            sent += 1
    return sent


async def push_request(
    repository: RequestRepository, client: SeerrClient, request_id: MediaRequestId
) -> bool:
    """Create one local request in Seerr. The caller holds the push lock."""
    from miramedia.database import release_session_before_external_io

    try:
        # Another worker can have sent or deleted it before the lock was free.
        row = await repository.get_request(request_id)
    except NotFoundError:
        return False
    if row.seerr_request_id is not None:
        return False
    try:
        tmdb_id = await resolve_tmdb(repository, client, row)
        if tmdb_id is None:
            log.debug(
                "Skipping Seerr push for %s: TMDB id unresolvable "
                "(external_id=%s metadata_provider=%s imdb=%s)",
                row.title,
                row.external_id,
                row.metadata_provider,
                row.imdb_id,
            )
            return False
        await release_session_before_external_io(repository.db)
        created = await client.create_request(
            _seerr_media_type_key(row.media_type),
            tmdb_id,
            seasons=row.season_numbers or None,
        )
        if created is None:
            return False
        # Save the link before the decision is sent. A failed approve must not
        # cause a second create in the next cycle.
        await repository.link_initial_seerr_request(
            row.id,
            seerr_request_id=created.request_id,
            seerr_media_id=created.media_id,
        )
    except httpx2.HTTPError:
        log.warning("Seerr push failed for request %s", row.title, exc_info=True)
        return False
    except ConflictError:
        log.warning(
            "Seerr answered with another request for %s, which is linked", row.title
        )
        return False
    await release_session_before_external_io(repository.db)
    try:
        await replay_pending_seerr_actions(
            repository, client, limit=1, seerr_request_id=created.request_id
        )
    except httpx2.HTTPError as exc:
        log.warning(
            "Seerr replay after initial link failed for request %s (%s)",
            row.title,
            type(exc).__name__,
        )
    return True


class SeerrSyncService:
    def __init__(self, repository: RequestRepository, client: SeerrClient) -> None:
        self.repository = repository
        self.client = client
        self.title_checks_left = 0

    def _title_check_is_due(self, key: tuple[str, int]) -> bool:
        if self.title_checks_left <= 0 or key in _CHECKED_TITLES:
            return False
        self.title_checks_left -= 1
        return True

    # ---- pull: Seerr -> mirror ----------------------------------------

    async def pull(self) -> int:
        from miramedia.database import release_session_before_external_io

        # Release session before the multi-page fetch so the asyncpg
        # conn isn't pinned idle-in-TX through it. The HTTP itself is
        # async (httpx2.AsyncClient) and does not block the event loop.
        await release_session_before_external_io(self.repository.db)
        try:
            seerr_requests = await self.client.iter_requests()
        except httpx2.HTTPError:
            log.warning("Seerr pull failed", exc_info=True)
            return 0

        remote_ids = {sr.request_id for sr in seerr_requests}
        await self.repository.confirm_delete_tombstones(remote_ids)

        metadata_cache: MetadataPassCache = {}
        tv_season_cache: TvSeasonAvailabilityPassCache = {}
        self.title_checks_left = _MAX_TITLE_CHECKS
        synced = 0
        for sr in seerr_requests:
            try:
                await self._upsert_one(sr, metadata_cache, tv_season_cache)
                synced += 1
            except Exception:
                log.exception("Failed to mirror Seerr request %s", sr.request_id)
                # A failed statement blocks the session for the next requests.
                await self.repository.db.rollback()
        if synced:
            log.info("Mirrored %s Seerr request(s)", synced)
        await self._delete_gone_requests(remote_ids)
        return synced

    async def _delete_gone_requests(self, remote_ids: set[int]) -> None:
        """Delete the copies of requests that were deleted in Seerr.

        A request of a MiraMedia user stays. The list can miss a request, so
        Seerr must confirm each one.
        """
        from miramedia.database import release_session_before_external_io

        mirrored = await self.repository.list_mirrored_seerr_ids()
        missing = [seerr_id for seerr_id in mirrored if seerr_id not in remote_ids]
        for seerr_id in missing[:_MAX_GONE_CHECKS]:
            await release_session_before_external_io(self.repository.db)
            try:
                gone = await self.client.request_is_gone(seerr_id)
            except httpx2.HTTPError:
                log.warning("Seerr did not answer for request %s", seerr_id)
                return
            if gone:
                await self.repository.delete_mirrored_request(seerr_id)
                log.info("Deleted the copy of Seerr request %s", seerr_id)

    async def _upsert_one(
        self,
        sr: SeerrRequest,
        metadata_cache: MetadataPassCache,
        tv_season_cache: TvSeasonAvailabilityPassCache | None = None,
    ) -> None:
        from miramedia.database import release_session_before_external_io

        existing = await self.repository.get_by_seerr_request_id(sr.request_id)

        effective_sr = sr
        if _needs_tv_season_detail_lookup(sr):
            tmdb_id = _valid_seerr_tmdb_id(sr.tmdb_id)
            if tmdb_id is not None:
                cache = tv_season_cache if tv_season_cache is not None else {}
                if tmdb_id not in cache:
                    await release_session_before_external_io(self.repository.db)
                    cache[tmdb_id] = await self.client.get_tv_season_availability(
                        tmdb_id
                    )
                detail_availability = cache[tmdb_id]
                if detail_availability is not None:
                    effective_sr = replace(sr, season_availability=detail_availability)

        imdb_id = effective_sr.imdb_id
        title: str | None = None
        if effective_sr.tmdb_id is not None:
            cache_key = (effective_sr.media_type, effective_sr.tmdb_id)
            complete = _local_metadata_complete(
                existing, effective_sr.media_type, effective_sr.tmdb_id
            )
            if complete:
                imdb_id = imdb_id or existing.imdb_id
            if complete and not (
                cache_key in metadata_cache or self._title_check_is_due(cache_key)
            ):
                title = existing.title
            else:
                resolved = metadata_cache.get(cache_key)
                if resolved is None:
                    await release_session_before_external_io(self.repository.db)
                    lookup_title, lookup_imdb = await self.client.resolve_title_imdb(
                        effective_sr.media_type, effective_sr.tmdb_id
                    )
                    resolved = ResolvedTitleMetadata(
                        title=lookup_title,
                        imdb_id=lookup_imdb,
                        is_fallback=is_seerr_fallback_title(
                            effective_sr.media_type, effective_sr.tmdb_id, lookup_title
                        ),
                    )
                    metadata_cache[cache_key] = resolved
                    _CHECKED_TITLES[cache_key] = True
                if resolved.is_fallback and _preserve_known_title_on_failed_lookup(
                    existing, effective_sr.media_type, effective_sr.tmdb_id
                ):
                    title = existing.title
                    imdb_id = imdb_id or existing.imdb_id
                else:
                    title = resolved.title
                    imdb_id = imdb_id or resolved.imdb_id
        if title is None:
            if existing is not None:
                title = existing.title
            elif effective_sr.tmdb_id is not None:
                title = seerr_fallback_title(
                    effective_sr.media_type, effective_sr.tmdb_id
                )
            else:
                title = effective_sr.media_type

        media_type = (
            MediaType.movie if effective_sr.media_type == "movie" else MediaType.show
        )
        # Native indexer fulfillment is IMDb-keyed; carry the IMDb id as the
        # external_id so the scheduler can resolve a release.
        external_id = imdb_id or (existing.external_id if existing else "") or ""

        row = MediaRequest(
            id=existing.id if existing else MediaRequestId(uuid.uuid4()),
            media_type=media_type,
            title=title,
            external_id=external_id,
            imdb_id=imdb_id,
            metadata_provider="native" if imdb_id else "",
            movie_id=existing.movie_id if existing else None,
            show_id=existing.show_id if existing else None,
            season_numbers=sorted(set(effective_sr.seasons)),
            status=map_seerr_status(effective_sr),
            source=RequestSource.seerr,
            tmdb_id=effective_sr.tmdb_id,
            seerr_request_id=effective_sr.request_id,
            seerr_media_id=effective_sr.media_id,
        )
        saved = await self.repository.upsert_seerr_request(row)
        if existing is not None and existing.status != saved.status:
            await tell_requester(self.repository.db, saved)

    # ---- push: native -> Seerr ----------------------------------------

    async def push(self) -> int:
        from miramedia.database import release_session_before_external_io

        pushed = 0
        await release_session_before_external_io(self.repository.db)
        async with advisory_lock(SEERR_PUSH_LOCK_KEY, wait=True):
            for row in await self.repository.list_native_unsynced():
                if await push_request(self.repository, self.client, row.id):
                    pushed += 1
        if pushed:
            log.info("Pushed %s native request(s) to Seerr", pushed)
        return pushed

    async def reconcile(self) -> None:
        """Run one full pass. Only the fulfillment task calls it, one at a time."""
        await replay_pending_seerr_actions(self.repository, self.client)
        await self.pull()
        await self.push()
        await self.repository.purge_closed_seerr_actions()
