"""Read viewing state from other servers, propose changes, and apply them when enabled."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig
from miramedia.database import release_session_before_external_io
from miramedia.movies.repository import MovieRepository
from miramedia.playback.bulk import UserMediaKey
from miramedia.playback.repository import PlaybackRepository, UserFileKey
from miramedia.playback.schemas import MediaKind as PlaybackMediaKind
from miramedia.playback.service import PlaybackService
from miramedia.shows.repository import ShowRepository
from miramedia.viewing_sync.config import (
    JellyfinViewingSyncConfig,
    ViewingSyncConfig,
)
from miramedia.viewing_sync.files import bulk_pick_playable_files
from miramedia.viewing_sync.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    guid_key,
    has_play_signal,
    jellyfin_item_to_event,
)
from miramedia.viewing_sync.matcher import (
    MediaCatalog,
    match_event_media,
    quarantine_from_match,
)
from miramedia.viewing_sync.metrics import inc as viewing_metric_inc
from miramedia.viewing_sync.proposal import (
    LocalViewingSnapshot,
    build_proposal,
    remote_at_too_far_in_future,
)
from miramedia.viewing_sync.push import LocalPlay, list_local_plays, send_plays
from miramedia.viewing_sync.redact import redact_secret_text
from miramedia.viewing_sync.repository import (
    ConnectorItemKey,
    ViewingSyncRepository,
)
from miramedia.viewing_sync.schemas import (
    ExternalViewingEvent,
    MatchConfidence,
    MediaMatchResult,
    ProposalAction,
    QuarantineReason,
    QuarantineRecord,
    ViewingProposal,
    ViewingSyncMetrics,
)
from miramedia.viewing_sync.trakt import client as trakt
from miramedia.viewing_sync.trakt.accounts import end_connection, usable_tokens

log = logging.getLogger(__name__)
_NAMES = {"jellyfin": "Jellyfin", "emby": "Emby", trakt.CONNECTOR: "Trakt"}


@dataclass(frozen=True, slots=True)
class _MatchedEvent:
    event: ExternalViewingEvent
    miramedia_user_id: UUID
    media_kind: PlaybackMediaKind
    media_id: UUID
    match: MediaMatchResult


@dataclass(slots=True)
class _FetchResult:
    events: list[ExternalViewingEvent]
    users_seen: int = 0
    users_missing: int = 0
    users_fetch_failed: int = 0
    # The reason of the first user that failed, without credentials.
    first_error: str | None = None
    user_max_remote_at: dict[str, datetime | None] = field(default_factory=dict)
    # Access tokens that Trakt refused.
    lost_tokens: list[str] = field(default_factory=list)

    def add_user(
        self, user: str, events: list[ExternalViewingEvent], *, now: datetime
    ) -> None:
        self.events.extend(events)
        self.user_max_remote_at[user] = max(
            (
                event.remote_at
                for event in events
                if event.remote_at is not None
                and not remote_at_too_far_in_future(event.remote_at, now=now)
            ),
            default=None,
        )


_Fetch = Callable[[dict[str, datetime | None]], _FetchResult]


def _log_failure(event: str, api_key: str) -> None:
    # exc_info would write the raw text of each chained exception.
    log.error(
        "%s\n%s", event, redact_secret_text(traceback.format_exc(), api_key=api_key)
    )


def _enabled_writes(cfg: ViewingSyncConfig) -> frozenset[ProposalAction]:
    writes = set()
    if cfg.apply_progress:
        writes.add(ProposalAction.upsert_progress)
    if cfg.apply_watched:
        writes.add(ProposalAction.set_derived_watched)
    return frozenset(writes)


def _cursor_key(cfg: ViewingSyncConfig, connector: str = "jellyfin") -> str:
    """Each set of write options has its own cursors.

    The first run with a new option thus reads all plays again, and applies the
    plays that were proposals only.
    """
    return (
        connector
        + ("+progress" if cfg.apply_progress else "")
        + ("+watched" if cfg.apply_watched else "")
    )


def _run_result(
    connector: str, fetched: _FetchResult, metrics: ViewingSyncMetrics
) -> tuple[str, str | None]:
    """Return the status of a run and the text that explains a problem."""
    problems: list[str] = []
    if fetched.users_missing:
        problems.append(
            f"{fetched.users_missing} mapped users are not in {_NAMES[connector]}."
        )
    if fetched.users_fetch_failed:
        problems.append(
            f"{fetched.users_fetch_failed} users could not be read: "
            f"{fetched.first_error}."
        )
    if metrics.apply_errors:
        problems.append(f"{metrics.apply_errors} items could not be written.")
    if metrics.push_errors:
        problems.append(
            f"The plays of {metrics.push_errors} users could not be sent to "
            f"{_NAMES[connector]}."
        )
    if not problems:
        return "success", None
    complete = fetched.users_seen > fetched.users_fetch_failed
    return "partial" if complete else "error", " ".join(problems)


class ViewingSyncService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repository = ViewingSyncRepository(db)
        self.playback = PlaybackRepository(db)

    async def poll_once(self) -> ViewingSyncMetrics | None:
        cfg = MiraMediaConfig().viewing_sync
        if not cfg.enabled:
            return None

        try:
            user_map = ViewingSyncConfig.validate_user_map(cfg.jellyfin.user_map)
        except ValueError as exc:
            reason = redact_secret_text(str(exc), api_key=cfg.jellyfin.api_key)
            log.warning("viewing_sync_config_error", extra={"reason": reason})
            viewing_metric_inc("viewing_sync_poll_errors")
            return None

        if not user_map:
            log.warning("viewing_sync_disabled_no_user_map")
            return None

        return await self._poll(
            cfg,
            connector=cfg.jellyfin.server,
            user_map=user_map,
            secret=cfg.jellyfin.api_key,
            fetch=partial(self._fetch_jellyfin_events, cfg.jellyfin, user_map),
        )

    async def poll_trakt(self) -> ViewingSyncMetrics | None:
        """Read the plays of the users who connected their Trakt account."""
        cfg = MiraMediaConfig().viewing_sync
        if not cfg.enabled or not cfg.trakt.client_id:
            return None
        tokens = await usable_tokens(self.db, cfg.trakt.client_id)
        if not tokens:
            return None
        return await self._poll(
            cfg,
            connector=trakt.CONNECTOR,
            user_map={str(user_id): user_id for user_id in tokens},
            secret="",
            fetch=partial(
                self._fetch_trakt_events,
                cfg.trakt.client_id,
                {str(user_id): token for user_id, token in tokens.items()},
            ),
        )

    async def _poll(
        self,
        cfg: ViewingSyncConfig,
        *,
        connector: str,
        user_map: dict[str, UUID],
        secret: str,
        fetch: _Fetch,
    ) -> ViewingSyncMetrics:
        writes = _enabled_writes(cfg)
        cursor_key = _cursor_key(cfg, connector)
        run_id = (await self.repository.start_run(connector)).id
        metrics = ViewingSyncMetrics(users_mapped=len(user_map))
        error_redacted: str | None = None
        status = "error"

        try:
            catalog = await self.repository.load_media_catalog()
            stored_cursors = await self.repository.get_user_cursors(
                cursor_key, list(user_map.keys())
            )
            # A cursor in the future would hide every later play.
            user_cursors = {
                user: None if remote_at_too_far_in_future(cursor) else cursor
                for user, cursor in stored_cursors.items()
            }
            await release_session_before_external_io(self.db)

            fetch_result = await asyncio.to_thread(fetch, user_cursors)
            for token in fetch_result.lost_tokens:
                await end_connection(self.db, token)
            metrics.users_seen = fetch_result.users_seen
            metrics.users_missing = fetch_result.users_missing
            metrics.errors += fetch_result.users_fetch_failed

            rows = await self._process_events_batch(
                run_id=run_id,
                events=fetch_result.events,
                user_map=user_map,
                catalog=catalog,
                metrics=metrics,
                writes=writes,
            )
            await self.db.commit()
            failed_users = await self._apply_proposals(
                [(row_id, item) for row_id, item in rows if item.action in writes],
                metrics=metrics,
                secret=secret,
            )

            for (
                connector_user_id,
                max_remote_at,
            ) in fetch_result.user_max_remote_at.items():
                if max_remote_at is not None and connector_user_id not in failed_users:
                    await self.repository.set_user_cursor(
                        cursor_key, connector_user_id, max_remote_at
                    )
            if cfg.push_plays and connector != trakt.CONNECTOR:
                await self._push(
                    cfg.jellyfin,
                    # A user that was not read is missing or has an error.
                    {
                        user: user_map[user]
                        for user in fetch_result.user_max_remote_at
                        if user not in failed_users
                    },
                    catalog,
                    metrics=metrics,
                )
            await self.repository.purge_stale_rows(
                retention_days=cfg.retention_days,
                retention_min_rows=cfg.retention_min_rows,
            )
            status, error_redacted = _run_result(connector, fetch_result, metrics)
        except JellyfinError as exc:
            metrics.errors += 1
            error_redacted = redact_secret_text(str(exc), api_key=secret)
            viewing_metric_inc("viewing_sync_poll_errors")
            log.warning("viewing_sync_poll_error", extra={"reason": error_redacted})
        except Exception as exc:  # noqa: BLE001
            await self.db.rollback()
            metrics.errors += 1
            error_redacted = f"Unexpected error: {type(exc).__name__}"
            viewing_metric_inc("viewing_sync_poll_errors")
            _log_failure("viewing_sync_poll_failed", secret)
        finally:
            await self.repository.finish_run(
                run_id,
                status=status,
                metrics=metrics.to_dict(),
                error_redacted=error_redacted,
            )
            log.info(
                "viewing_sync_summary",
                extra={"connector": connector, "status": status, **metrics.to_dict()},
            )

        return metrics

    async def _process_events_batch(
        self,
        *,
        run_id: UUID,
        events: list[ExternalViewingEvent],
        user_map: dict[str, UUID],
        catalog: MediaCatalog,
        metrics: ViewingSyncMetrics,
        writes: frozenset[ProposalAction] = frozenset(),
    ) -> list[tuple[UUID, ViewingProposal]]:
        """Match the events and store the results. Return the stored proposals."""
        quarantine_records: list[QuarantineRecord] = []
        matched_events: list[_MatchedEvent] = []

        for event in events:
            metrics.items_seen += 1
            metrics.items_with_play_signal += 1
            viewing_metric_inc("viewing_sync_items_seen")

            miramedia_user_id = user_map.get(event.connector_user_id)
            if miramedia_user_id is None:
                record = QuarantineRecord(
                    reason=QuarantineReason.unmapped_user,
                    connector_user_id=event.connector_user_id,
                    connector_item_id=event.connector_item_id,
                    item_type=event.media_kind.value,
                    provider_ids=dict(event.provider_ids),
                    title=event.title,
                    year=event.year,
                    series_name=event.series_name,
                    season=event.season_number,
                    episode=event.episode_number,
                )
                quarantine_records.append(record)
                metrics.record_quarantine(record)
                viewing_metric_inc("viewing_sync_quarantined")
                continue

            match = match_event_media(event, catalog=catalog)
            if match.confidence != MatchConfidence.unique or match.media_id is None:
                record = quarantine_from_match(event, match)
                if record is not None:
                    quarantine_records.append(record)
                    metrics.record_quarantine(record)
                    viewing_metric_inc("viewing_sync_quarantined")
                continue

            metrics.unique_matches += 1
            viewing_metric_inc("viewing_sync_unique_matches")

            playback_kind = (
                PlaybackMediaKind.movie
                if match.media_kind and match.media_kind.value == "movie"
                else PlaybackMediaKind.episode
            )
            matched_events.append(
                _MatchedEvent(
                    event=event,
                    miramedia_user_id=miramedia_user_id,
                    media_kind=playback_kind,
                    media_id=match.media_id,
                    match=match,
                )
            )

        proposals: list[ViewingProposal] = []
        if matched_events:
            proposals, matched_quarantines = await self._resolve_matched_events(
                matched_events=matched_events,
                metrics=metrics,
                writes=writes,
            )
            quarantine_records.extend(matched_quarantines)

        await self.repository.insert_quarantines_batch(run_id, quarantine_records)
        row_ids = await self.repository.insert_proposals_batch(run_id, proposals)
        return list(zip(row_ids, proposals, strict=True))

    async def _resolve_matched_events(
        self,
        *,
        matched_events: list[_MatchedEvent],
        metrics: ViewingSyncMetrics,
        writes: frozenset[ProposalAction],
    ) -> tuple[list[ViewingProposal], list[QuarantineRecord]]:
        media_keys = [
            UserMediaKey(
                user_id=item.miramedia_user_id,
                media_kind=item.media_kind,
                media_id=item.media_id,
            )
            for item in matched_events
        ]
        connector_keys = [
            ConnectorItemKey(
                connector=item.event.connector,
                connector_user_id=item.event.connector_user_id,
                connector_item_id=item.event.connector_item_id,
            )
            for item in matched_events
        ]

        playables = await bulk_pick_playable_files(self.db, media_keys)
        file_keys = [
            UserFileKey(
                user_id=item.miramedia_user_id,
                file_id=playable.file_id,
                media_kind=item.media_kind,
            )
            for item in matched_events
            if (
                playable := playables.get(
                    UserMediaKey(
                        user_id=item.miramedia_user_id,
                        media_kind=item.media_kind,
                        media_id=item.media_id,
                    )
                )
            )
            is not None
        ]

        # One session cannot run two statements at the same time.
        progress_map = await self.playback.bulk_get_progress(file_keys)
        watch_map = await self.playback.bulk_get_watched(media_keys)
        prior_digests = await self.repository.bulk_get_prior_digests(
            connector_keys, writes=writes
        )

        resolved: list[ViewingProposal] = []
        quarantine_records: list[QuarantineRecord] = []

        for item in matched_events:
            media_key = UserMediaKey(
                user_id=item.miramedia_user_id,
                media_kind=item.media_kind,
                media_id=item.media_id,
            )
            event = item.event

            playable = playables.get(media_key)
            if playable is None:
                record = QuarantineRecord(
                    reason=QuarantineReason.no_playable_file,
                    connector_user_id=event.connector_user_id,
                    connector_item_id=event.connector_item_id,
                    item_type=event.media_kind.value,
                    provider_ids=dict(event.provider_ids),
                    candidate_mira_ids=(item.media_id,),
                    title=event.title,
                    year=event.year,
                    series_name=event.series_name,
                    season=event.season_number,
                    episode=event.episode_number,
                )
                quarantine_records.append(record)
                metrics.record_quarantine(record)
                viewing_metric_inc("viewing_sync_quarantined")
                continue

            connector_key = ConnectorItemKey(
                connector=event.connector,
                connector_user_id=event.connector_user_id,
                connector_item_id=event.connector_item_id,
            )
            file_key = UserFileKey(
                user_id=item.miramedia_user_id,
                file_id=playable.file_id,
                media_kind=item.media_kind,
            )
            local_progress = progress_map.get(file_key)
            local_watch = watch_map.get(media_key)
            prior_digest = prior_digests.get(connector_key)

            proposal = build_proposal(
                event,
                miramedia_user_id=item.miramedia_user_id,
                match=item.match,
                file_id=playable.file_id,
                local=LocalViewingSnapshot(
                    progress=local_progress,
                    watch=local_watch,
                ),
                prior_digest=prior_digest,
            )

            if proposal.action == ProposalAction.quarantine:
                record = QuarantineRecord(
                    reason=QuarantineReason.clock_skew,
                    connector_user_id=event.connector_user_id,
                    connector_item_id=event.connector_item_id,
                    item_type=event.media_kind.value,
                    provider_ids=dict(event.provider_ids),
                    candidate_mira_ids=(item.media_id,),
                    title=event.title,
                    year=event.year,
                    series_name=event.series_name,
                    season=event.season_number,
                    episode=event.episode_number,
                )
                quarantine_records.append(record)
                metrics.record_quarantine(record)
                viewing_metric_inc("viewing_sync_quarantined")
                continue

            metrics.record_proposal(proposal)
            # An unchanged item needs no new row.
            if proposal.reason != "same_digest":
                resolved.append(proposal)

        return resolved, quarantine_records

    async def _apply_proposals(
        self,
        rows: list[tuple[UUID, ViewingProposal]],
        *,
        metrics: ViewingSyncMetrics,
        secret: str,
    ) -> set[str]:
        """Write the proposals. Return the external users with a failed write.

        A write that runs again changes nothing, because its date is not newer.
        """
        playback = PlaybackService(
            self.playback, MovieRepository(self.db), ShowRepository(self.db)
        )
        applied: list[UUID] = []
        failed_users: set[str] = set()
        for row_id, proposal in rows:
            if (
                proposal.miramedia_user_id is None
                or proposal.file_id is None
                or proposal.media_kind is None
                or proposal.remote_at is None
            ):
                continue
            completed = proposal.action == ProposalAction.set_derived_watched
            duration_ms = proposal.duration_ms or 0
            try:
                await playback.import_play(
                    user_id=proposal.miramedia_user_id,
                    file_id=proposal.file_id,
                    media_kind=PlaybackMediaKind(proposal.media_kind.value),
                    # Jellyfin sets the position of a completed title to 0.
                    position_ms=duration_ms if completed else proposal.position_ms or 0,
                    duration_ms=duration_ms,
                    completed=completed,
                    played_at=proposal.remote_at,
                )
            except Exception:  # noqa: BLE001
                await self.db.rollback()
                metrics.apply_errors += 1
                failed_users.add(proposal.connector_user_id)
                _log_failure("viewing_sync_apply_failed", secret)
            else:
                applied.append(row_id)
        await self.repository.mark_applied(applied)
        await self.db.commit()
        metrics.applied += len(applied)
        return failed_users

    async def _push(
        self,
        cfg: JellyfinViewingSyncConfig,
        user_map: dict[str, UUID],
        catalog: MediaCatalog,
        *,
        metrics: ViewingSyncMetrics,
    ) -> None:
        """Send the plays since the last run to the external server."""
        cursor_key = f"{cfg.server}>push"
        cursors = await self.repository.get_user_cursors(cursor_key, list(user_map))
        for external_user, user_id in user_map.items():
            plays = await list_local_plays(self.db, user_id, cursors[external_user])
            if not plays:
                continue
            await self.db.commit()
            try:
                metrics.pushed += await asyncio.to_thread(
                    _send, cfg, external_user, plays, catalog
                )
            except Exception as exc:  # noqa: BLE001
                # The cursor stays, so the next run sends these plays again.
                metrics.push_errors += 1
                if not isinstance(exc, JellyfinError):
                    _log_failure("viewing_sync_push_failed", cfg.api_key)
                continue
            await self.repository.set_user_cursor(
                cursor_key, external_user, plays[-1].played_at
            )

    @staticmethod
    def _fetch_jellyfin_events(
        cfg: JellyfinViewingSyncConfig,
        user_map: dict[str, UUID],
        user_cursors: dict[str, datetime | None],
    ) -> _FetchResult:
        result = _FetchResult(events=[])
        fetch_now = datetime.now(UTC)
        series_ids: dict[str, dict[str, str]] = {}
        with open_client(cfg) as client:
            known_users = {guid_key(user.id) for user in client.list_users()}
            for jellyfin_user_id in user_map:
                if guid_key(jellyfin_user_id) not in known_users:
                    result.users_missing += 1
                    viewing_metric_inc("viewing_sync_users_missing")
                    log.warning(
                        "viewing_sync_user_missing",
                        extra={"connector_user_id": jellyfin_user_id},
                    )
                    continue
                result.users_seen += 1
                try:
                    events = _read_user_events(
                        client,
                        jellyfin_user_id,
                        connector=cfg.server,
                        since=user_cursors.get(jellyfin_user_id),
                        series_ids=series_ids,
                    )
                except Exception as exc:  # noqa: BLE001
                    # One user must not stop the others.
                    result.users_fetch_failed += 1
                    viewing_metric_inc("viewing_sync_user_fetch_errors")
                    if isinstance(exc, JellyfinError):
                        reason = redact_secret_text(str(exc), api_key=cfg.api_key)
                    else:
                        reason = type(exc).__name__
                        _log_failure("viewing_sync_poll_failed", cfg.api_key)
                    result.first_error = result.first_error or reason
                    log.warning(
                        "viewing_sync_user_fetch_error",
                        extra={
                            "connector_user_id": jellyfin_user_id,
                            "reason": reason,
                        },
                    )
                    continue
                result.add_user(jellyfin_user_id, events, now=fetch_now)
        return result

    @staticmethod
    def _fetch_trakt_events(
        client_id: str,
        tokens: dict[str, str],
        user_cursors: dict[str, datetime | None],
    ) -> _FetchResult:
        result = _FetchResult(events=[])
        now = datetime.now(UTC)
        for user, token in tokens.items():
            result.users_seen += 1
            try:
                with trakt.TraktClient(client_id, token) as client:
                    events = trakt.read_events(client, user, user_cursors.get(user))
            except Exception as exc:  # noqa: BLE001
                # One user must not stop the others.
                result.users_fetch_failed += 1
                viewing_metric_inc("viewing_sync_user_fetch_errors")
                if isinstance(exc, trakt.TraktAccountLostError):
                    result.lost_tokens.append(token)
                if isinstance(exc, trakt.TraktError):
                    reason = str(exc).rstrip(".")
                else:
                    reason = type(exc).__name__
                    _log_failure("viewing_sync_poll_failed", token)
                result.first_error = result.first_error or reason
                log.warning(
                    "viewing_sync_user_fetch_error",
                    extra={"connector_user_id": user, "reason": reason},
                )
                continue
            result.add_user(user, events, now=now)
        return result


def open_client(cfg: JellyfinViewingSyncConfig) -> JellyfinClient:
    return JellyfinClient(
        url=cfg.url,
        api_key=cfg.api_key,
        timeout_seconds=cfg.timeout_seconds,
        allow_private_network=cfg.allow_private_network,
        allow_insecure_transport=cfg.allow_insecure_transport,
        server=cfg.server,
    )


def _send(
    cfg: JellyfinViewingSyncConfig,
    external_user: str,
    plays: list[LocalPlay],
    catalog: MediaCatalog,
) -> int:
    with open_client(cfg) as client:
        return send_plays(client, external_user, plays, catalog)


def _read_user_events(
    client: JellyfinClient,
    jellyfin_user_id: str,
    *,
    connector: str,
    since: datetime | None,
    series_ids: dict[str, dict[str, str]],
) -> list[ExternalViewingEvent]:
    """Read the played items of a user. ``series_ids`` keeps the series of the run."""
    played = [
        raw
        for raw in client.iter_user_items(jellyfin_user_id, min_last_played_date=since)
        if has_play_signal(raw)
    ]
    unknown = {guid_key(str(raw["SeriesId"])) for raw in played if raw.get("SeriesId")}
    unknown -= series_ids.keys()
    if unknown:
        series_ids.update(client.series_provider_ids(jellyfin_user_id, unknown))
    events: dict[str, ExternalViewingEvent] = {}
    for raw in played:
        event = jellyfin_item_to_event(
            raw,
            connector=connector,
            connector_user_id=jellyfin_user_id,
            series_ids=series_ids,
        )
        # A play during the read can move an item to a second page.
        if event is not None:
            events.setdefault(event.connector_item_id, event)
    return list(events.values())
