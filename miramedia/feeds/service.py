"""Poll the release feeds, match each release, and store one decision for it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig
from miramedia.database import release_session_before_external_io
from miramedia.feeds.bind import (
    FeedBindResult,
    bind_feed_envelope_indexed,
    build_feed_catalog,
)
from miramedia.feeds.gates import evaluate_observe_gates, evaluate_unmatched_observe
from miramedia.feeds.metrics import inc as feed_metric_inc
from miramedia.feeds.poller import (
    FeedPoller,
    FeedPollResult,
    jackett_feed_indexer_keys,
    list_feed_sites,
    prowlarr_feed_indexer_ids,
)
from miramedia.feeds.redact import redact_download_url, redact_provider_guid
from miramedia.feeds.repository import (
    FeedItemIdentity,
    FeedObservationInsert,
    FeedRepository,
    FeedSourceClaim,
    feed_item_identity,
)
from miramedia.feeds.schemas import FeedDecision, FeedEnvelope
from miramedia.indexers import catalog, health
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.schemas import IndexerSiteRead

log = logging.getLogger(__name__)

# Much shorter than the lease, so that one slow item cannot use all of it.
_LEASE_RENEW_SECONDS = 30.0


class FeedLeaseLostError(Exception):
    """Another worker claimed the source."""


@dataclass(frozen=True, slots=True)
class FeedMatch:
    """A wanted title for which a feed showed a suitable new release."""

    media_type: Literal["movie", "show"]
    media_id: UUID
    # Empty for a movie, and for a show release without a season.
    season_numbers: frozenset[int] = frozenset()


def _match(envelope: FeedEnvelope, bind: FeedBindResult) -> FeedMatch:
    if bind.media_type is None or bind.media_id is None:
        msg = "An unmatched release has no title"
        raise ValueError(msg)
    return FeedMatch(
        bind.media_type,
        bind.media_id,
        frozenset(envelope.result.season) if bind.media_type == "show" else frozenset(),
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _maxage_cutoffs(
    now: datetime,
    watermark_pub_date: datetime | None,
    maxage_days: int,
) -> tuple[datetime, datetime]:
    """Return absolute retention floor and watermark-relative ordering bound."""
    absolute_retention_cutoff = now - timedelta(days=maxage_days)
    if watermark_pub_date is None:
        watermark_ordering_cutoff = absolute_retention_cutoff
    else:
        watermark_ordering_cutoff = watermark_pub_date - timedelta(days=maxage_days)
    return absolute_retention_cutoff, watermark_ordering_cutoff


class FeedObserveService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repository = FeedRepository(db)
        self.poller = FeedPoller()

    async def sync_sources(self) -> None:
        cfg = MiraMediaConfig().indexers
        if cfg.jackett.enabled:
            keys = jackett_feed_indexer_keys()
            for key in keys:
                await self.repository.upsert_source(
                    backend="jackett",
                    indexer_key=key,
                    protocol="torznab",
                    name=key,
                    enabled=True,
                )
            await self.repository.disable_sources_not_in("jackett", set(keys))
        else:
            await self.repository.disable_sources_not_in("jackett", set())

        if cfg.prowlarr.enabled:
            await release_session_before_external_io(self.db)
            indexers = await asyncio.to_thread(prowlarr_feed_indexer_ids)
            # ``None`` is a failed request: keep the sources as they are.
            if indexers is not None:
                for iid, name in indexers:
                    await self.repository.upsert_source(
                        backend="prowlarr",
                        indexer_key=str(iid),
                        protocol="newznab",
                        name=name,
                        enabled=True,
                    )
                await self.repository.disable_sources_not_in(
                    "prowlarr", {str(iid) for iid, _ in indexers}
                )
        else:
            await self.repository.disable_sources_not_in("prowlarr", set())

        sites = await list_feed_sites(self.db) if cfg.native.enabled else []
        for backend in ("torznab", "native"):
            backend_sites = [site for site in sites if site.site_type == backend]
            for site in backend_sites:
                await self.repository.upsert_source(
                    backend=backend,
                    indexer_key=str(site.id),
                    protocol=backend,
                    name=site.name,
                    enabled=True,
                )
            await self.repository.disable_sources_not_in(
                backend, {str(site.id) for site in backend_sites}
            )

    async def poll_due_sources(self) -> list[FeedMatch]:
        """Poll each due source one time. Return the wanted titles they matched."""
        misc = MiraMediaConfig().misc
        if not misc.release_feeds_enabled:
            return []

        await self.sync_sources()
        await self.db.commit()
        interval_seconds = misc.release_feeds_poll_interval_minutes * 60
        stop_at = time.monotonic() + interval_seconds
        matches: set[FeedMatch] = set()
        while time.monotonic() < stop_at:
            claim = await self.repository.claim_source(FeedRepository.lease_owner_id())
            if claim is None:
                break
            await self.db.commit()
            try:
                matches |= await self._poll_claim(claim)
            except Exception:
                # The hold is stored. The other sources do not depend on this one.
                log.exception(
                    "feed_poll_failed",
                    extra={"source": f"{claim.backend}:{claim.indexer_key}"},
                )
        return sorted(matches, key=lambda match: str(match.media_id))

    async def _poll_claim(self, claim: FeedSourceClaim) -> set[FeedMatch]:
        try:
            matches = await self._poll_source(claim)
            await self.db.commit()
        except Exception as exc:
            feed_metric_inc("feed_poll_errors")
            await self._hold_after_error(claim, exc)
            raise
        return matches

    async def _hold_after_error(self, claim: FeedSourceClaim, exc: Exception) -> None:
        """Store the hold. A failure here must not hide the first error."""
        try:
            await self.db.rollback()
            await self.repository.record_poll_hold(
                claim.id, lease_owner=claim.lease_owner, reason=type(exc).__name__
            )
            await self.db.commit()
        except Exception:
            log.exception(
                "feed_poll_hold_failed",
                extra={"source": f"{claim.backend}:{claim.indexer_key}"},
            )
            with contextlib.suppress(Exception):
                await self.db.rollback()

    async def _keep_lease(self, claim: FeedSourceClaim) -> None:
        """Store a new end of the lease. Raise when another worker has the source."""
        if not await self.repository.renew_lease(
            claim.id, lease_owner=claim.lease_owner
        ):
            raise FeedLeaseLostError
        await self.db.commit()

    async def _poll_source(self, claim: FeedSourceClaim) -> set[FeedMatch]:
        """Read, decide, and store one page. The caller commits."""
        try:
            return await self._observe_source(claim)
        except FeedLeaseLostError:
            await self.db.rollback()
            log.warning(
                "feed_poll_abandoned",
                extra={
                    "source": f"{claim.backend}:{claim.indexer_key}",
                    "reason": "lease lost",
                },
            )
            return set()

    async def _hold(self, claim: FeedSourceClaim, reason: str) -> None:
        log.warning(
            "feed_poll_hold",
            extra={
                "source": f"{claim.backend}:{claim.indexer_key}",
                "reason": reason,
            },
        )
        await self.repository.record_poll_hold(
            claim.id, lease_owner=claim.lease_owner, reason=reason
        )
        feed_metric_inc("feed_poll_errors")

    async def _read_site(
        self, claim: FeedSourceClaim, site: IndexerSiteRead
    ) -> FeedPollResult | None:
        # The feed owns its retry counter and watermark. Site health decides only
        # whether network I/O can start. Never count a blocked poll as a failure.
        budget = 120.0
        lease = await health.reserve(site.id, "latest", site.config_revision, budget)
        if lease.reason:
            await self.repository.record_poll_hold(
                claim.id,
                lease_owner=claim.lease_owner,
                reason=lease.reason,
                increment_failures=False,
            )
            return None
        worker = health.ReadWorker()
        with health.collect("latest", deadline=time.monotonic() + budget) as attempt:
            try:
                async with asyncio.timeout(budget):
                    poll = await worker.run(self._fetch_source, claim, site)
                await self._keep_lease(claim)
                if not attempt.reason and (poll.parse_error or poll.http_error):
                    attempt.reason = "drift" if poll.parse_error else "transport"
                outcome = attempt.outcome(lease, len(poll.envelopes))
            except (asyncio.CancelledError, FeedLeaseLostError):
                await worker.complete(lease, attempt.outcome(lease, 0, "cancelled"))
                raise
            except Exception as exc:
                health.note_exception(exc)
                await worker.complete(lease, attempt.outcome(lease, 0))
                raise
        if not await worker.complete(lease, outcome):
            await self.repository.record_poll_hold(
                claim.id,
                lease_owner=claim.lease_owner,
                reason="superseded",
                increment_failures=False,
            )
            return None
        for entry in poll.envelopes:
            entry.result.source_site_id = site.id
            entry.result.source_config_revision = site.config_revision
            entry.result.source_backend = "native"
            entry.result.source_priority = site.priority
        return poll

    async def _observe_source(self, claim: FeedSourceClaim) -> set[FeedMatch]:
        misc = MiraMediaConfig().misc
        site: IndexerSiteRead | None = None
        if claim.backend in ("torznab", "native"):
            row = await self.db.get(IndexerSite, UUID(claim.indexer_key))
            if row is None:
                await self._hold(claim, "site missing")
                return set()
            site = IndexerSiteRead.model_validate(row)

        await release_session_before_external_io(self.db)
        if site is not None:
            poll_result = await self._read_site(claim, site)
            if poll_result is None:
                return set()
        else:
            poll_result = await asyncio.to_thread(self._fetch_source, claim, site)
        error = poll_result.http_error or poll_result.parse_error
        if error:
            await self._hold(claim, error)
            return set()
        if site is None:
            await self._keep_lease(claim)

        # Everything below stores or logs the GUID, so only the safe form goes on.
        envelopes = [
            envelope.model_copy(
                update={"provider_guid": redact_provider_guid(envelope.provider_guid)}
            )
            if envelope.provider_guid
            else envelope
            for envelope in self._filter_by_maxage(
                poll_result.envelopes,
                claim.watermark_pub_date,
                misc.release_feeds_maxage_days,
            )
        ]
        for _ in envelopes:
            feed_metric_inc("feed_items_seen")

        decided = await self._decide(claim, envelopes) if envelopes else []
        inserted = await self.repository.bulk_insert_observations(
            claim.id, [observation for observation, _ in decided]
        )
        watermark = self._advance_watermark(
            claim.watermark_pub_date,
            [e.pub_date for e in envelopes if e.pub_date],
            len(poll_result.envelopes),
        )
        guids = [e.provider_guid for e in envelopes if e.provider_guid]
        # The items and the result are one transaction. Without the lease, neither
        # is stored. Half an interval, so that the next run finds the source due.
        if not await self.repository.record_poll_success(
            claim.id,
            lease_owner=claim.lease_owner,
            watermark_pub_date=watermark,
            watermark_guid=guids[-1] if guids else claim.watermark_guid,
            next_poll_in=timedelta(
                seconds=misc.release_feeds_poll_interval_minutes * 30
            ),
        ):
            raise FeedLeaseLostError
        if envelopes:
            await self.repository.purge_stale_items(claim.id)

        matches: set[FeedMatch] = set()
        for observation, bind in decided:
            identity = feed_item_identity(
                observation.envelope, observation.download_url_redacted
            )
            if identity not in inserted:
                continue
            if (
                site
                and site.site_type == "native"
                and bind.media_type
                and bind.media_id
                and catalog.enabled()
            ):
                await catalog.observe_feed(
                    self.db,
                    site_id=site.id,
                    media_type=bind.media_type,
                    media_id=bind.media_id,
                    result=observation.envelope.result,
                    published_at=observation.envelope.pub_date,
                )
            if observation.decision == FeedDecision.would_grab:
                matches.add(_match(observation.envelope, bind))
            log.info(
                "feed_decision",
                extra={
                    "guid": observation.envelope.provider_guid,
                    "indexer": observation.envelope.result.indexer,
                    "bound_media_id": str(bind.media_id) if bind.media_id else None,
                    "decision": observation.decision.value,
                    "score": observation.score,
                },
            )
        log.info(
            "feed_poll_ok",
            extra={
                "source": f"{claim.backend}:{claim.indexer_key}",
                "item_count": len(envelopes),
                "advanced_watermark": watermark != claim.watermark_pub_date,
            },
        )
        return matches

    async def _decide(
        self, claim: FeedSourceClaim, envelopes: list[FeedEnvelope]
    ) -> list[tuple[FeedObservationInsert, FeedBindResult]]:
        """Match and judge each new item. The lease stays valid during the work."""
        from miramedia.background_services import bg_movie_service, bg_show_service

        new: dict[FeedItemIdentity, tuple[FeedEnvelope, str]] = {}
        for envelope in envelopes:
            redacted_url = redact_download_url(envelope.result.download_url)
            new.setdefault(
                feed_item_identity(envelope, redacted_url), (envelope, redacted_url)
            )
        known = await self.repository.lookup_existing_identities(claim.id, list(new))
        await self.db.commit()

        decided: list[tuple[FeedObservationInsert, FeedBindResult]] = []
        async with bg_movie_service() as movie_svc, bg_show_service() as show_svc:
            catalog = build_feed_catalog(
                movies=await movie_svc.get_all_movies(),
                shows=await show_svc.get_all_shows(),
                global_continuous_download=MiraMediaConfig().misc.continuous_download,
            )
            renew_at = time.monotonic() + _LEASE_RENEW_SECONDS
            for identity, (envelope, redacted_url) in new.items():
                if identity in known:
                    continue
                if time.monotonic() >= renew_at:
                    await self._keep_lease(claim)
                    renew_at = time.monotonic() + _LEASE_RENEW_SECONDS

                bind = bind_feed_envelope_indexed(envelope, catalog)
                score: int | None = None
                if bind.media_type is None:
                    decision = await evaluate_unmatched_observe(envelope)
                    feed_metric_inc("feed_items_unmatched")
                else:
                    decision, score = await evaluate_observe_gates(
                        envelope,
                        media_type=bind.media_type,
                        movie=bind.movie,
                        show=bind.show,
                        movie_service=movie_svc if bind.media_type == "movie" else None,
                        show_service=show_svc if bind.media_type == "show" else None,
                        torrent_service=movie_svc.torrent_service,
                    )
                    if decision == FeedDecision.would_grab:
                        feed_metric_inc("feed_would_grab")
                decided.append(
                    (
                        FeedObservationInsert(
                            envelope=envelope,
                            download_url_redacted=redacted_url,
                            bound_media_type=bind.media_type,
                            bound_media_id=bind.media_id,
                            decision=decision,
                            score=score,
                        ),
                        bind,
                    )
                )
        return decided

    def _fetch_source(
        self, claim: FeedSourceClaim, site: IndexerSiteRead | None = None
    ) -> FeedPollResult:
        if claim.backend == "jackett":
            return self.poller.poll_jackett(claim.indexer_key)
        if claim.backend == "prowlarr":
            return self.poller.poll_prowlarr(int(claim.indexer_key))
        if site is None:
            return FeedPollResult(envelopes=[], http_error="unknown backend")
        if claim.backend == "native":
            return self.poller.poll_native_site(site)
        return self.poller.poll_torznab_site(site)

    @staticmethod
    def _filter_by_maxage(
        envelopes: list[FeedEnvelope],
        watermark_pub_date: datetime | None,
        maxage_days: int,
    ) -> list[FeedEnvelope]:
        if maxage_days <= 0:
            return envelopes
        absolute_retention_cutoff, watermark_ordering_cutoff = _maxage_cutoffs(
            _utc_now(),
            watermark_pub_date,
            maxage_days,
        )
        ordering_cutoff = min(absolute_retention_cutoff, watermark_ordering_cutoff)
        kept: list[FeedEnvelope] = []
        for envelope in envelopes:
            if envelope.pub_date is None:
                kept.append(envelope)
                continue
            if envelope.pub_date < absolute_retention_cutoff:
                continue
            if envelope.pub_date >= ordering_cutoff:
                kept.append(envelope)
            elif envelope.provider_guid:
                # Late/out-of-order GUID still accepted within absolute retention.
                kept.append(envelope)
        return kept

    @staticmethod
    def _advance_watermark(
        current: datetime | None,
        processed_dates: list[datetime],
        page_count: int,
    ) -> datetime | None:
        if not processed_dates:
            return current
        max_date = max(processed_dates)
        if current is None or max_date > current:
            return max_date
        # Page complete heuristic: fewer than limit means we likely saw everything new.
        if page_count < 500:
            return max(current, max_date)
        return current
