"""DB-free characterization tests for FeedObserveService (plan 438)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from miramedia.feeds.poller import FeedPollResult
from miramedia.feeds.repository import (
    FeedItemIdentity,
    FeedObservationInsert,
    FeedRepository,
    FeedSourceClaim,
    feed_item_identity,
    poll_retry_backoff_seconds,
)
from miramedia.feeds.schemas import FeedDecision, FeedEnvelope
from miramedia.feeds.service import FeedObserveService
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.schemas import Movie, MovieId
from tests.fakes import build_movie_service, build_show_service


def _run(coro):
    return asyncio.run(coro)


def _feed_config(
    *,
    release_feeds_enabled: bool = True,
    release_feeds_maxage_days: int = 7,
    continuous_download: bool = True,
    jackett_enabled: bool = False,
    prowlarr_enabled: bool = False,
    native_enabled: bool = False,
    jackett_indexers: list[str] | None = None,
):
    indexers = SimpleNamespace(
        jackett=SimpleNamespace(
            enabled=jackett_enabled,
            indexers=jackett_indexers or [],
        ),
        prowlarr=SimpleNamespace(enabled=prowlarr_enabled),
        native=SimpleNamespace(enabled=native_enabled),
        timeout_seconds=30,
    )
    misc = SimpleNamespace(
        release_feeds_enabled=release_feeds_enabled,
        release_feeds_maxage_days=release_feeds_maxage_days,
        continuous_download=continuous_download,
    )
    return SimpleNamespace(indexers=indexers, misc=misc)


def _source(**overrides) -> FeedSourceClaim:
    values = {
        "id": uuid4(),
        "backend": "jackett",
        "indexer_key": "idx-a",
        "protocol": "torznab",
        "watermark_pub_date": datetime(2024, 6, 1, tzinfo=UTC),
        "watermark_guid": "wm-guid",
        "lease_owner": "lease-owner-test",
    }
    values.update(overrides)
    return FeedSourceClaim(**values)


def _envelope(
    *,
    guid: str | None = "guid-1",
    pub_date: datetime | None = None,
    title: str = "Mystery Title 2020 1080p BluRay",
    imdb_id: str | None = None,
    info_hash: str | None = None,
    download_url: str = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
) -> FeedEnvelope:
    return FeedEnvelope(
        result=IndexerQueryResult(
            title=title,
            download_url=download_url,
            seeders=5,
            flags=[],
            size=1_000_000,
            usenet=False,
            age=1,
            indexer="test-indexer",
        ),
        provider_guid=guid,
        pub_date=pub_date or datetime.now(UTC),
        imdb_id=imdb_id,
        info_hash=info_hash,
    )


class _StoredFeedSource:
    def __init__(
        self,
        *,
        backend: str,
        indexer_key: str,
        protocol: str,
        enabled: bool,
        source_id: UUID | None = None,
        watermark_pub_date: datetime | None = None,
        watermark_guid: str | None = None,
    ) -> None:
        self.id = source_id or uuid4()
        self.backend = backend
        self.indexer_key = indexer_key
        self.protocol = protocol
        self.enabled = enabled
        self.watermark_pub_date = watermark_pub_date
        self.watermark_guid = watermark_guid


class RecordingFeedRepository:
    """Records repository calls without touching the database."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.claimed_source: FeedSourceClaim | None = None
        self.existing_identities: set[FeedItemIdentity] = set()
        self.bulk_inserted_identities: set[FeedItemIdentity] | None = None
        self.sources: dict[tuple[str, str], _StoredFeedSource] = {}

    def _record(self, name: str, *args, **kwargs) -> None:
        self.calls.append((name, args, kwargs))

    def call_names(self) -> list[str]:
        return [name for name, _, _ in self.calls]

    def enabled_keys(self, backend: str) -> set[str]:
        return {
            key
            for (b, key), stored in self.sources.items()
            if b == backend and stored.enabled
        }

    def seed_source(
        self,
        *,
        backend: str,
        indexer_key: str,
        protocol: str = "torznab",
        enabled: bool = True,
        watermark_pub_date: datetime | None = None,
        watermark_guid: str | None = None,
    ) -> _StoredFeedSource:
        stored = _StoredFeedSource(
            backend=backend,
            indexer_key=indexer_key,
            protocol=protocol,
            enabled=enabled,
            watermark_pub_date=watermark_pub_date,
            watermark_guid=watermark_guid,
        )
        self.sources[(backend, indexer_key)] = stored
        return stored

    async def upsert_source(self, **kwargs):
        self._record("upsert_source", kwargs=kwargs)
        backend = kwargs["backend"]
        indexer_key = kwargs["indexer_key"]
        key = (backend, indexer_key)
        existing = self.sources.get(key)
        stored = _StoredFeedSource(
            backend=backend,
            indexer_key=indexer_key,
            protocol=kwargs["protocol"],
            enabled=kwargs.get("enabled", True),
            source_id=existing.id if existing else None,
            watermark_pub_date=existing.watermark_pub_date if existing else None,
            watermark_guid=existing.watermark_guid if existing else None,
        )
        self.sources[key] = stored

    async def disable_sources_not_in(
        self, backend: str, indexer_keys: set[str]
    ) -> None:
        self._record("disable_sources_not_in", backend, indexer_keys)
        if not indexer_keys:
            for (b, _key), stored in self.sources.items():
                if b == backend:
                    stored.enabled = False
        else:
            for (b, key), stored in self.sources.items():
                if b == backend and key not in indexer_keys:
                    stored.enabled = False

    async def claim_source(self, lease_owner: str) -> FeedSourceClaim | None:
        self._record("claim_source", lease_owner)
        if self.claimed_source is None:
            return None
        stored = self.sources.get(
            (self.claimed_source.backend, self.claimed_source.indexer_key)
        )
        if stored is not None and not stored.enabled:
            return None
        return FeedSourceClaim(
            id=self.claimed_source.id,
            backend=self.claimed_source.backend,
            indexer_key=self.claimed_source.indexer_key,
            protocol=self.claimed_source.protocol,
            watermark_pub_date=self.claimed_source.watermark_pub_date,
            watermark_guid=self.claimed_source.watermark_guid,
            lease_owner=lease_owner,
        )

    async def renew_lease(self, source_id: UUID, *, lease_owner: str) -> bool:
        self._record("renew_lease", source_id, lease_owner=lease_owner)
        return True

    async def release_lease(self, source_id: UUID, *, lease_owner: str) -> bool:
        self._record("release_lease", source_id, lease_owner=lease_owner)
        return True

    async def record_poll_hold(
        self, source_id: UUID, *, lease_owner: str, reason: str, **kwargs
    ) -> bool:
        self._record(
            "record_poll_hold",
            source_id,
            lease_owner=lease_owner,
            reason=reason,
            **kwargs,
        )
        return True

    async def record_poll_success(
        self,
        source_id: UUID,
        *,
        lease_owner: str,
        watermark_pub_date: datetime | None,
        watermark_guid: str | None,
    ) -> bool:
        self._record(
            "record_poll_success",
            source_id,
            lease_owner=lease_owner,
            watermark_pub_date=watermark_pub_date,
            watermark_guid=watermark_guid,
        )
        return True

    async def lookup_existing_identities(
        self,
        source_id: UUID,
        identities: list[FeedItemIdentity],
    ) -> set[FeedItemIdentity]:
        self._record(
            "lookup_existing_identities",
            source_id,
            identities=identities,
        )
        return {
            identity for identity in identities if identity in self.existing_identities
        }

    async def bulk_insert_observations(
        self,
        source_id: UUID,
        observations: list[FeedObservationInsert],
    ) -> set[FeedItemIdentity]:
        self._record(
            "bulk_insert_observations",
            source_id,
            observations=observations,
        )
        if self.bulk_inserted_identities is None:
            return {
                feed_item_identity(obs.envelope, obs.download_url_redacted)
                for obs in observations
            }
        return {
            feed_item_identity(obs.envelope, obs.download_url_redacted)
            for obs in observations
            if feed_item_identity(obs.envelope, obs.download_url_redacted)
            in self.bulk_inserted_identities
        }

    async def purge_stale_items(self, source_id: UUID | None = None) -> int:
        self._record("purge_stale_items", source_id)
        return 0


def _service(repo: RecordingFeedRepository | None = None) -> FeedObserveService:
    db = MagicMock()
    db.commit = AsyncMock()
    db.close = AsyncMock()
    db.get = AsyncMock(return_value=None)
    svc = FeedObserveService(db=db)
    svc.repository = repo or RecordingFeedRepository()
    return svc


def _bg_services(movie_svc, show_svc):
    @asynccontextmanager
    async def bg_movie():
        yield movie_svc

    @asynccontextmanager
    async def bg_show():
        yield show_svc

    return (
        patch("miramedia.background_services.bg_movie_service", bg_movie),
        patch("miramedia.background_services.bg_show_service", bg_show),
    )


def _forbid_downloads(movie_svc, show_svc) -> None:
    for svc in (movie_svc, show_svc):
        svc.download_torrent = AsyncMock(
            side_effect=AssertionError("observe-only must not download")
        )
        svc.torrent_service.download_and_link = AsyncMock(
            side_effect=AssertionError("observe-only must not download_and_link")
        )
        svc.torrent_service.download = AsyncMock(
            side_effect=AssertionError("observe-only must not download torrents")
        )


def test_poll_once_returns_immediately_when_feeds_disabled():
    repo = RecordingFeedRepository()
    svc = _service(repo)

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(release_feeds_enabled=False),
    ):
        _run(svc.poll_once())

    assert repo.calls == []


def test_poll_once_syncs_and_returns_when_no_source_claimed():
    repo = RecordingFeedRepository()
    repo.claimed_source = None
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=True),
        ),
        patch("miramedia.feeds.service.jackett_feed_indexer_keys", return_value=["a"]),
        patch.object(svc, "_poll_source", AsyncMock()) as poll_source,
    ):
        _run(svc.poll_once())

    assert repo.call_names() == [
        "upsert_source",
        "disable_sources_not_in",
        "disable_sources_not_in",
        "disable_sources_not_in",
        "claim_source",
    ]
    poll_source.assert_not_awaited()


def test_sync_sources_jackett_upserts_and_disables_stale():
    repo = RecordingFeedRepository()
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=True),
        ),
        patch(
            "miramedia.feeds.service.jackett_feed_indexer_keys",
            return_value=["alpha", "beta"],
        ),
    ):
        _run(svc.sync_sources())

    assert repo.call_names() == [
        "upsert_source",
        "upsert_source",
        "disable_sources_not_in",
        "disable_sources_not_in",
        "disable_sources_not_in",
    ]
    assert repo.calls[0][2]["kwargs"] == {
        "backend": "jackett",
        "indexer_key": "alpha",
        "protocol": "torznab",
        "enabled": True,
    }
    assert repo.calls[2][1] == ("jackett", {"alpha", "beta"})


def test_sync_sources_prowlarr_upserts_and_disables_stale():
    repo = RecordingFeedRepository()
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(prowlarr_enabled=True),
        ),
        patch(
            "miramedia.feeds.service.prowlarr_feed_indexer_ids",
            return_value=[(7, "Indexer Seven"), (9, "Indexer Nine")],
        ),
    ):
        _run(svc.sync_sources())

    assert repo.call_names() == [
        "disable_sources_not_in",
        "upsert_source",
        "upsert_source",
        "disable_sources_not_in",
        "disable_sources_not_in",
    ]
    upsert_calls = [call for call in repo.calls if call[0] == "upsert_source"]
    assert upsert_calls[0][2]["kwargs"]["backend"] == "prowlarr"
    assert upsert_calls[0][2]["kwargs"]["indexer_key"] == "7"
    assert upsert_calls[0][2]["kwargs"]["protocol"] == "newznab"
    prowlarr_disable = next(
        call
        for call in repo.calls
        if call[0] == "disable_sources_not_in" and call[1][0] == "prowlarr"
    )
    assert prowlarr_disable[1] == ("prowlarr", {"7", "9"})


def test_sync_sources_keeps_prowlarr_sources_when_prowlarr_does_not_answer():
    repo = RecordingFeedRepository()
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(prowlarr_enabled=True),
        ),
        patch("miramedia.feeds.service.prowlarr_feed_indexer_ids", return_value=None),
    ):
        _run(svc.sync_sources())

    disabled = [c[1][0] for c in repo.calls if c[0] == "disable_sources_not_in"]
    assert "prowlarr" not in disabled


def test_sync_sources_native_torznab_upserts_and_disables_stale():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    site_id = uuid4()
    site = IndexerSite(
        id=site_id,
        name="Native",
        site_type="torznab",
        url="https://example.test/api",
        api_key="secret",
    )

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(native_enabled=True),
        ),
        patch(
            "miramedia.feeds.service.list_native_torznab_sites",
            AsyncMock(return_value=[site]),
        ),
    ):
        _run(svc.sync_sources())

    assert repo.call_names() == [
        "disable_sources_not_in",
        "disable_sources_not_in",
        "upsert_source",
        "disable_sources_not_in",
    ]
    upsert_calls = [call for call in repo.calls if call[0] == "upsert_source"]
    assert upsert_calls[0][2]["kwargs"] == {
        "backend": "torznab",
        "indexer_key": str(site_id),
        "protocol": "torznab",
        "enabled": True,
    }
    disable_calls = [call for call in repo.calls if call[0] == "disable_sources_not_in"]
    assert disable_calls[-1][1] == ("torznab", {str(site_id)})


def test_sync_sources_disables_jackett_when_backend_disabled():
    repo = RecordingFeedRepository()
    repo.seed_source(backend="jackett", indexer_key="alpha", protocol="torznab")
    repo.seed_source(backend="jackett", indexer_key="beta", protocol="torznab")
    svc = _service(repo)

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(jackett_enabled=False),
    ):
        _run(svc.sync_sources())

    assert repo.enabled_keys("jackett") == set()
    disable_calls = [call for call in repo.calls if call[0] == "disable_sources_not_in"]
    assert len(disable_calls) == 3
    assert disable_calls[0][1] == ("jackett", set())


def test_sync_sources_disabling_one_backend_leaves_others_enabled():
    repo = RecordingFeedRepository()
    repo.seed_source(backend="jackett", indexer_key="j1")
    repo.seed_source(backend="prowlarr", indexer_key="42", protocol="newznab")
    native_id = str(uuid4())
    repo.seed_source(backend="torznab", indexer_key=native_id)
    svc = _service(repo)
    site = IndexerSite(
        id=UUID(native_id),
        name="Native",
        site_type="torznab",
        url="https://example.test/api",
        api_key="secret",
    )

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(
                jackett_enabled=True,
                prowlarr_enabled=False,
                native_enabled=True,
            ),
        ),
        patch(
            "miramedia.feeds.service.jackett_feed_indexer_keys",
            return_value=["j1"],
        ),
        patch(
            "miramedia.feeds.service.list_native_torznab_sites",
            AsyncMock(return_value=[site]),
        ),
    ):
        _run(svc.sync_sources())

    assert repo.enabled_keys("jackett") == {"j1"}
    assert repo.enabled_keys("prowlarr") == set()
    assert repo.enabled_keys("torznab") == {native_id}
    disable_backends = [
        call[1][0] for call in repo.calls if call[0] == "disable_sources_not_in"
    ]
    assert "prowlarr" in disable_backends


def test_sync_sources_reenable_restores_only_current_indexers():
    repo = RecordingFeedRepository()
    watermark = datetime(2024, 3, 15, tzinfo=UTC)
    repo.seed_source(
        backend="jackett",
        indexer_key="stale",
        watermark_pub_date=watermark,
        watermark_guid="wm-keep",
    )
    repo.seed_source(backend="jackett", indexer_key="live")
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=False),
        ),
    ):
        _run(svc.sync_sources())
    assert repo.enabled_keys("jackett") == set()

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=True),
        ),
        patch(
            "miramedia.feeds.service.jackett_feed_indexer_keys",
            return_value=["live"],
        ),
    ):
        _run(svc.sync_sources())

    assert repo.enabled_keys("jackett") == {"live"}
    stale = repo.sources[("jackett", "stale")]
    assert stale.enabled is False
    assert stale.watermark_pub_date == watermark
    assert stale.watermark_guid == "wm-keep"
    live = repo.sources[("jackett", "live")]
    assert live.enabled is True


def test_sync_sources_all_backends_disabled():
    repo = RecordingFeedRepository()
    repo.seed_source(backend="jackett", indexer_key="j1")
    repo.seed_source(backend="prowlarr", indexer_key="9", protocol="newznab")
    repo.seed_source(backend="torznab", indexer_key="native-1")
    svc = _service(repo)

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(),
    ):
        _run(svc.sync_sources())

    assert repo.enabled_keys("jackett") == set()
    assert repo.enabled_keys("prowlarr") == set()
    assert repo.enabled_keys("torznab") == set()
    assert repo.call_names() == [
        "disable_sources_not_in",
        "disable_sources_not_in",
        "disable_sources_not_in",
    ]


def test_sync_sources_never_configured_leaves_empty_store_unchanged():
    repo = RecordingFeedRepository()
    svc = _service(repo)

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(),
    ):
        _run(svc.sync_sources())

    assert repo.sources == {}
    assert len(repo.calls) == 3


def test_poll_once_does_not_claim_disabled_backend_source():
    repo = RecordingFeedRepository()
    stored = repo.seed_source(backend="jackett", indexer_key="idx-a", enabled=False)
    repo.claimed_source = _source(
        id=stored.id,
        backend="jackett",
        indexer_key="idx-a",
    )
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=False),
        ),
        patch.object(svc, "_poll_source", AsyncMock()) as poll_source,
    ):
        _run(svc.poll_once())

    assert repo.call_names()[-1] == "claim_source"
    assert repo.call_names().count("disable_sources_not_in") == 3
    poll_source.assert_not_awaited()


def test_poll_once_claims_source_and_polls():
    repo = RecordingFeedRepository()
    source = _source()
    repo.claimed_source = source
    svc = _service(repo)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch.object(FeedRepository, "lease_owner_id", return_value="lease-owner-1"),
        patch.object(svc, "sync_sources", AsyncMock()) as sync_sources,
        patch.object(svc, "_poll_source", AsyncMock()) as poll_source,
    ):
        _run(svc.poll_once())

    sync_sources.assert_awaited_once()
    assert repo.calls[0] == ("claim_source", ("lease-owner-1",), {})
    poll_source.assert_awaited_once()
    polled = poll_source.await_args.args[0]
    assert isinstance(polled, FeedSourceClaim)
    assert polled.id == source.id
    assert polled.lease_owner == "lease-owner-1"


def test_poll_once_records_hold_when_poll_raises():
    repo = RecordingFeedRepository()
    source = _source()
    repo.claimed_source = source
    svc = _service(repo)
    svc.db.rollback = AsyncMock()

    async def _boom(_claim: FeedSourceClaim) -> None:
        msg = "poll failed"
        raise RuntimeError(msg)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch.object(FeedRepository, "lease_owner_id", return_value="lease-owner-1"),
        patch.object(svc, "sync_sources", AsyncMock()),
        patch.object(svc, "_poll_source", _boom),
    ):
        with pytest.raises(RuntimeError, match="poll failed"):
            _run(svc.poll_once())

    assert repo.call_names() == ["claim_source", "record_poll_hold"]
    assert repo.calls[1][2]["lease_owner"] == "lease-owner-1"
    assert repo.calls[1][2]["reason"] == "RuntimeError"
    svc.db.rollback.assert_awaited_once()
    assert svc.db.commit.await_count == 2


def test_poll_once_preserves_poll_error_when_recovery_rollbacks_fail():
    poll_error = RuntimeError("poll failed")
    recovery_rollback_error = OSError("recovery rollback failed")

    async def _boom(_claim: FeedSourceClaim) -> None:
        raise poll_error

    repo = RecordingFeedRepository()
    source = _source()
    repo.claimed_source = source
    svc = _service(repo)
    svc.db.rollback = AsyncMock(side_effect=recovery_rollback_error)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch.object(FeedRepository, "lease_owner_id", return_value="lease-owner-1"),
        patch.object(svc, "sync_sources", AsyncMock()),
        patch.object(svc, "_poll_source", _boom),
    ):
        with pytest.raises(RuntimeError) as raised:
            _run(svc.poll_once())

    assert raised.value is poll_error
    assert repo.call_names() == ["claim_source"]
    svc.db.rollback.assert_awaited_once()

    repo = RecordingFeedRepository()
    source = _source()
    repo.claimed_source = source
    svc = _service(repo)
    svc.db.rollback = AsyncMock(side_effect=[None, recovery_rollback_error])
    svc.db.commit = AsyncMock(side_effect=[None, RuntimeError("hold commit failed")])

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch.object(FeedRepository, "lease_owner_id", return_value="lease-owner-1"),
        patch.object(svc, "sync_sources", AsyncMock()),
        patch.object(svc, "_poll_source", _boom),
    ):
        with pytest.raises(RuntimeError) as raised:
            _run(svc.poll_once())

    assert raised.value is poll_error
    assert repo.call_names() == ["claim_source", "record_poll_hold"]
    assert svc.db.rollback.await_count == 2


def test_poll_once_commits_lease_before_poll():
    repo = RecordingFeedRepository()
    source = _source()
    repo.claimed_source = source
    svc = _service(repo)
    order: list[str] = []

    async def _track_commit() -> None:
        order.append("commit")

    async def _poll(_claim: FeedSourceClaim) -> None:
        order.append("poll")

    svc.db.commit = AsyncMock(side_effect=_track_commit)

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch.object(svc, "sync_sources", AsyncMock()),
        patch.object(svc, "_poll_source", _poll),
    ):
        _run(svc.poll_once())

    assert order == ["commit", "poll"]
    assert svc.db.commit.await_count == 1


def test_poll_source_releases_session_before_fetch():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    source = _source()
    order: list[str] = []

    async def _release(_db: object) -> None:
        order.append("release")

    def _fetch(_claim: FeedSourceClaim, _site=None):
        order.append("fetch")
        return FeedPollResult(envelopes=[], http_error="HTTP 503")

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch(
            "miramedia.feeds.service.release_session_before_external_io",
            side_effect=_release,
        ),
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    assert order == ["release", "fetch"]
    assert repo.call_names() == ["record_poll_hold"]


def test_poll_source_torznab_missing_site_records_hold():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    site_id = uuid4()
    source = _source(backend="torznab", indexer_key=str(site_id))
    svc.db.get = AsyncMock(return_value=None)

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(),
    ):
        _run(svc._poll_source(source))

    svc.db.get.assert_awaited_once_with(IndexerSite, site_id)
    assert repo.calls == [
        (
            "record_poll_hold",
            (source.id,),
            {"lease_owner": source.lease_owner, "reason": "site missing"},
        ),
    ]


def test_poll_source_http_error_records_hold_without_insert():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    source = _source()

    def _fetch(_claim: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[], http_error="HTTP 503")

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch(
            "miramedia.feeds.service.release_session_before_external_io",
            AsyncMock(),
        ),
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    assert repo.call_names() == ["record_poll_hold"]
    assert repo.calls[-1] == (
        "record_poll_hold",
        (source.id,),
        {"lease_owner": source.lease_owner, "reason": "HTTP 503"},
    )
    assert "bulk_insert_observations" not in repo.call_names()


def test_poll_source_parse_error_records_hold_without_insert():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    source = _source()

    def _fetch(_claim: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[], parse_error="xml parse failed")

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch(
            "miramedia.feeds.service.release_session_before_external_io",
            AsyncMock(),
        ),
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    assert repo.call_names() == ["record_poll_hold"]
    assert repo.calls[-1] == (
        "record_poll_hold",
        (source.id,),
        {"lease_owner": source.lease_owner, "reason": "xml parse failed"},
    )
    assert "bulk_insert_observations" not in repo.call_names()


def test_poll_source_empty_filtered_envelopes_keeps_watermarks():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    watermark = datetime(2024, 6, 1, tzinfo=UTC)
    source = _source(
        watermark_pub_date=watermark,
        watermark_guid="keep-guid",
    )
    stale = FeedEnvelope(
        result=IndexerQueryResult(
            title="Old Release 2010 720p",
            download_url="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            seeders=1,
            flags=[],
            size=1,
            usenet=False,
            age=30,
            indexer="test-indexer",
        ),
        provider_guid=None,
        pub_date=watermark - timedelta(days=30),
    )

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[stale])

    with patch(
        "miramedia.feeds.service.MiraMediaConfig",
        return_value=_feed_config(release_feeds_maxage_days=7),
    ):
        with patch.object(svc, "_fetch_source", _fetch):
            _run(svc._poll_source(source))

    assert repo.call_names() == ["renew_lease", "record_poll_success"]
    assert repo.calls[-1] == (
        "record_poll_success",
        (source.id,),
        {
            "lease_owner": source.lease_owner,
            "watermark_pub_date": watermark,
            "watermark_guid": "keep-guid",
        },
    )


def test_poll_source_skips_duplicate_items_without_insert():
    repo = RecordingFeedRepository()
    repo.existing_identities = {FeedItemIdentity("guid", "guid-1")}
    svc = _service(repo)
    source = _source()
    envelope = _envelope()
    movie_svc, _, _ = build_movie_service()
    show_svc, _, _ = build_show_service()
    _forbid_downloads(movie_svc, show_svc)
    movie_svc.get_all_movies = AsyncMock(return_value=[])
    show_svc.get_all_shows = AsyncMock(return_value=[])

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[envelope])

    bg_movie_patch, bg_show_patch = _bg_services(movie_svc, show_svc)
    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        bg_movie_patch,
        bg_show_patch,
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    assert repo.call_names() == [
        "renew_lease",
        "lookup_existing_identities",
        "bulk_insert_observations",
        "record_poll_success",
        "purge_stale_items",
    ]
    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert bulk_calls[0][2]["observations"] == []


def test_poll_source_records_unmatched_observation():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    source = _source()
    envelope = _envelope(title="Unknown Series S01E01 1080p")
    movie_svc, _, _ = build_movie_service()
    show_svc, _, _ = build_show_service()
    _forbid_downloads(movie_svc, show_svc)
    movie_svc.get_all_movies = AsyncMock(return_value=[])
    show_svc.get_all_shows = AsyncMock(return_value=[])

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[envelope])

    bg_movie_patch, bg_show_patch = _bg_services(movie_svc, show_svc)
    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        bg_movie_patch,
        bg_show_patch,
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert len(bulk_calls) == 1
    assert len(bulk_calls[0][2]["observations"]) == 1
    assert bulk_calls[0][2]["observations"][0].decision == FeedDecision.unmatched
    assert bulk_calls[0][2]["observations"][0].bound_media_type is None


def test_poll_source_records_matched_would_grab_without_downloads():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    source = _source()
    movie_id = MovieId(uuid4())
    movie = Movie(
        id=movie_id,
        name="Inception",
        year=2010,
        library="default",
        overview="",
        metadata_provider="tmdb",
        external_id="1",
        imdb_id="tt1375666",
        skipped=False,
        continuous_download=True,
    )
    envelope = _envelope(imdb_id="tt1375666", title="Inception 2010 1080p BluRay")
    movie_svc, _, _ = build_movie_service()
    show_svc, _, _ = build_show_service()
    _forbid_downloads(movie_svc, show_svc)
    movie_svc.get_all_movies = AsyncMock(return_value=[movie])
    show_svc.get_all_shows = AsyncMock(return_value=[])

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[envelope])

    evaluate_gates = AsyncMock(return_value=(FeedDecision.would_grab, 88))
    bg_movie_patch, bg_show_patch = _bg_services(movie_svc, show_svc)
    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        bg_movie_patch,
        bg_show_patch,
        patch.object(svc, "_fetch_source", _fetch),
        patch("miramedia.feeds.service.evaluate_observe_gates", evaluate_gates),
    ):
        _run(svc._poll_source(source))

    evaluate_gates.assert_awaited_once()
    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert len(bulk_calls) == 1
    assert len(bulk_calls[0][2]["observations"]) == 1
    assert bulk_calls[0][2]["observations"][0].decision == FeedDecision.would_grab
    assert bulk_calls[0][2]["observations"][0].bound_media_type == "movie"
    assert bulk_calls[0][2]["observations"][0].bound_media_id == movie_id
    assert bulk_calls[0][2]["observations"][0].score == 88


def test_poll_source_success_advances_watermark_clears_lease_and_purges_stale():
    repo = RecordingFeedRepository()
    svc = _service(repo)
    now = datetime.now(UTC)
    old_watermark = now - timedelta(days=30)
    new_pub_date = now - timedelta(days=1)
    source = _source(
        watermark_pub_date=old_watermark,
        watermark_guid="old-guid",
    )
    envelope = _envelope(guid="new-guid", pub_date=new_pub_date)
    movie_svc, _, _ = build_movie_service()
    show_svc, _, _ = build_show_service()
    _forbid_downloads(movie_svc, show_svc)
    movie_svc.get_all_movies = AsyncMock(return_value=[])
    show_svc.get_all_shows = AsyncMock(return_value=[])

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[envelope])

    bg_movie_patch, bg_show_patch = _bg_services(movie_svc, show_svc)
    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        bg_movie_patch,
        bg_show_patch,
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    assert repo.call_names()[0] == "renew_lease"
    success_calls = [call for call in repo.calls if call[0] == "record_poll_success"]
    assert len(success_calls) == 1
    assert success_calls[0][2]["watermark_pub_date"] == new_pub_date
    assert success_calls[0][2]["watermark_guid"] == "new-guid"
    assert repo.call_names()[-1] == "purge_stale_items"
    assert repo.calls[-1][1] == (source.id,)


def test_poll_source_abandons_when_renew_fails():
    repo = RecordingFeedRepository()
    renew = AsyncMock(return_value=False)
    repo.renew_lease = renew  # type: ignore[method-assign]
    svc = _service(repo)
    source = _source()
    envelope = _envelope()

    def _fetch(_claim: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=[envelope])

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        patch(
            "miramedia.feeds.service.release_session_before_external_io",
            AsyncMock(),
        ),
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))

    renew.assert_awaited_once_with(source.id, lease_owner=source.lease_owner)
    assert "record_poll_success" not in repo.call_names()
    assert "bulk_insert_observations" not in repo.call_names()


def _poll_with_envelopes(
    repo: RecordingFeedRepository,
    source: FeedSourceClaim,
    envelopes: list[FeedEnvelope],
) -> None:
    svc = _service(repo)
    movie_svc, _, _ = build_movie_service()
    show_svc, _, _ = build_show_service()
    _forbid_downloads(movie_svc, show_svc)
    movie_svc.get_all_movies = AsyncMock(return_value=[])
    show_svc.get_all_shows = AsyncMock(return_value=[])

    def _fetch(_feed_source_obj: FeedSourceClaim, _site=None):
        return FeedPollResult(envelopes=envelopes)

    bg_movie_patch, bg_show_patch = _bg_services(movie_svc, show_svc)
    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(),
        ),
        bg_movie_patch,
        bg_show_patch,
        patch.object(svc, "_fetch_source", _fetch),
    ):
        _run(svc._poll_source(source))


def test_poll_source_skips_duplicate_guid_from_db():
    repo = RecordingFeedRepository()
    repo.existing_identities = {FeedItemIdentity("guid", "dup-guid")}
    source = _source()
    envelope = _envelope(guid="dup-guid")

    _poll_with_envelopes(repo, source, [envelope])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert bulk_calls[0][2]["observations"] == []


def test_poll_source_skips_duplicate_info_hash_from_db():
    repo = RecordingFeedRepository()
    repo.existing_identities = {FeedItemIdentity("info_hash", "abc123")}
    source = _source()
    envelope = _envelope(guid=None, info_hash="abc123")

    _poll_with_envelopes(repo, source, [envelope])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert bulk_calls[0][2]["observations"] == []


def test_poll_source_skips_duplicate_redacted_url_from_db():
    repo = RecordingFeedRepository()
    redacted = "magnet:?xt=urn:btih:<redacted>"
    repo.existing_identities = {FeedItemIdentity("url", redacted)}
    source = _source()
    envelope = _envelope(
        guid=None,
        info_hash=None,
        download_url="magnet:?xt=urn:btih:deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
    )

    with patch("miramedia.feeds.service.redact_download_url", return_value=redacted):
        _poll_with_envelopes(repo, source, [envelope])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert bulk_calls[0][2]["observations"] == []


_CREDENTIAL_HOST = "credential-tracker.example"
_SYNTH_CRED_USER = "synthetic_poll_user"
_SYNTH_CRED_PASS = "synthetic_poll_pass"


def _http_download_url(*, user: str, password: str, path: str = "/download") -> str:
    return f"http://{user}:{password}@{_CREDENTIAL_HOST}{path}"


def test_poll_source_credential_observation_stores_safe_url():
    repo = RecordingFeedRepository()
    source = _source()
    original = _http_download_url(user=_SYNTH_CRED_USER, password=_SYNTH_CRED_PASS)
    envelope = _envelope(
        guid=None,
        info_hash=None,
        download_url=original,
        title="Credential URL Release 2020 1080p",
    )

    _poll_with_envelopes(repo, source, [envelope])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 1
    stored = observations[0].download_url_redacted
    assert _SYNTH_CRED_USER not in stored
    assert _SYNTH_CRED_PASS not in stored
    assert stored.startswith(f"http://{_CREDENTIAL_HOST}/")
    assert observations[0].envelope.result.download_url == original


def test_poll_source_credential_same_path_different_userinfo_one_observation():
    repo = RecordingFeedRepository()
    source = _source()
    first = _envelope(
        guid=None,
        info_hash=None,
        download_url=_http_download_url(user="first_user", password="first_pass"),
        title="First Credential Release 2020 1080p",
    )
    second = _envelope(
        guid=None,
        info_hash=None,
        download_url=_http_download_url(user="second_user", password="second_pass"),
        title="Second Credential Release 2020 1080p",
    )

    _poll_with_envelopes(repo, source, [first, second])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 1
    assert (
        observations[0].envelope.result.title == "First Credential Release 2020 1080p"
    )


def _polled_observations(
    source: FeedSourceClaim,
    envelope: FeedEnvelope,
    existing: set[FeedItemIdentity] | None = None,
) -> list[FeedObservationInsert]:
    repo = RecordingFeedRepository()
    repo.existing_identities = existing or set()
    _poll_with_envelopes(repo, source, [envelope])
    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    return bulk_calls[0][2]["observations"]


def _stored_rows(observations: list[FeedObservationInsert]) -> dict[str, object]:
    """Return the values that the real repository sends to the database."""
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    _run(FeedRepository(db).bulk_insert_observations(uuid4(), observations))
    return db.execute.await_args.args[0].compile().params


@pytest.mark.parametrize(
    "guid",
    [
        f"https://{_CREDENTIAL_HOST}/dl/42/{_SYNTH_CRED_PASS}/file.torrent",
        None,
    ],
    ids=["guid-is-url", "no-guid"],
)
def test_poll_source_passkey_is_not_stored_or_logged_and_item_is_kept_once(
    guid: str | None, caplog: pytest.LogCaptureFixture
):
    source = _source()
    envelope = _envelope(
        guid=guid,
        info_hash=None,
        download_url=f"https://{_CREDENTIAL_HOST}/dl/42/{_SYNTH_CRED_PASS}/file.torrent",
    )

    repo = RecordingFeedRepository()
    with caplog.at_level("DEBUG", logger="miramedia.feeds"):
        _poll_with_envelopes(repo, source, [envelope])
    calls = {call[0]: call[2] for call in repo.calls}
    observations = calls["bulk_insert_observations"]["observations"]

    assert len(observations) == 1
    assert _SYNTH_CRED_PASS not in str(_stored_rows(observations))
    assert _SYNTH_CRED_PASS not in str(calls["record_poll_success"])
    assert "feed_decision" in caplog.messages
    assert _SYNTH_CRED_PASS not in str([record.__dict__ for record in caplog.records])

    stored = {
        feed_item_identity(row.envelope, row.download_url_redacted)
        for row in observations
    }
    assert _polled_observations(source, envelope, stored) == []


def test_poll_source_skips_known_url_when_credentials_change():
    source = _source()

    def item(user: str, password: str) -> FeedEnvelope:
        return _envelope(
            guid=None,
            info_hash=None,
            download_url=_http_download_url(user=user, password=password),
        )

    first = _polled_observations(source, item("first_user", "first_pass"))
    stored = {
        feed_item_identity(row.envelope, row.download_url_redacted) for row in first
    }

    assert len(stored) == 1
    assert _polled_observations(source, item("next_user", "next_pass"), stored) == []


def test_poll_source_credential_guid_priority_over_url_userinfo():
    repo = RecordingFeedRepository()
    source = _source()
    envelope = _envelope(
        guid="guid-with-credential-url",
        info_hash=None,
        download_url=_http_download_url(
            user=_SYNTH_CRED_USER, password=_SYNTH_CRED_PASS
        ),
    )

    _poll_with_envelopes(repo, source, [envelope])

    lookup_calls = [
        call for call in repo.calls if call[0] == "lookup_existing_identities"
    ]
    identities = lookup_calls[0][2]["identities"]
    assert identities == [FeedItemIdentity("guid", "guid-with-credential-url")]


def test_poll_source_credential_info_hash_priority_over_url_userinfo():
    repo = RecordingFeedRepository()
    source = _source()
    envelope = _envelope(
        guid=None,
        info_hash="deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
        download_url=_http_download_url(
            user=_SYNTH_CRED_USER, password=_SYNTH_CRED_PASS
        ),
    )

    _poll_with_envelopes(repo, source, [envelope])

    lookup_calls = [
        call for call in repo.calls if call[0] == "lookup_existing_identities"
    ]
    identities = lookup_calls[0][2]["identities"]
    assert identities == [
        FeedItemIdentity("info_hash", "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")
    ]


def test_poll_source_credential_legacy_userinfo_url_does_not_match_clean():
    legacy = _http_download_url(user="legacy_user", password="legacy_pass")
    repo = RecordingFeedRepository()
    repo.existing_identities = {FeedItemIdentity("url", legacy)}
    source = _source()
    envelope = _envelope(
        guid=None,
        info_hash=None,
        download_url=legacy,
    )

    _poll_with_envelopes(repo, source, [envelope])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 1
    assert "legacy_pass" not in observations[0].download_url_redacted


def test_poll_source_mixed_new_and_existing_page_inserts_only_new():
    repo = RecordingFeedRepository()
    repo.existing_identities = {FeedItemIdentity("guid", "old-guid")}
    source = _source()
    existing = _envelope(guid="old-guid", title="Old Release 2019 720p")
    new_item = _envelope(guid="new-guid", title="Unknown Series S01E01 1080p")

    _poll_with_envelopes(repo, source, [existing, new_item])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 1
    assert observations[0].envelope.provider_guid == "new-guid"


def test_poll_source_same_page_duplicate_guid_first_envelope_wins():
    repo = RecordingFeedRepository()
    source = _source()
    first = _envelope(guid="same-guid", title="First Release 2020 1080p")
    second = _envelope(guid="same-guid", title="Second Release 2020 1080p")

    _poll_with_envelopes(repo, source, [first, second])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 1
    assert observations[0].envelope.result.title == "First Release 2020 1080p"


def test_poll_source_conflicting_identities_on_same_page_both_inserted():
    repo = RecordingFeedRepository()
    source = _source()
    hash_only = FeedEnvelope(
        result=IndexerQueryResult(
            title="Hash Only 2020 1080p",
            download_url="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            seeders=5,
            flags=[],
            size=1,
            usenet=False,
            age=1,
            indexer="test-indexer",
        ),
        provider_guid=None,
        pub_date=datetime.now(UTC),
        info_hash="shared-hash",
    )
    guid_and_hash = FeedEnvelope(
        result=IndexerQueryResult(
            title="Guid And Hash 2020 1080p",
            download_url="magnet:?xt=urn:btih:fedcba9876543210fedcba9876543210fedcba98",
            seeders=5,
            flags=[],
            size=1,
            usenet=False,
            age=1,
            indexer="test-indexer",
        ),
        provider_guid="guid-with-hash",
        pub_date=datetime.now(UTC),
        info_hash="shared-hash",
    )

    _poll_with_envelopes(repo, source, [hash_only, guid_and_hash])

    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    observations = bulk_calls[0][2]["observations"]
    assert len(observations) == 2
    assert observations[0].envelope.info_hash == "shared-hash"
    assert observations[0].envelope.provider_guid is None
    assert observations[1].envelope.provider_guid == "guid-with-hash"


def test_poll_source_uses_bounded_repository_calls_for_large_page():
    repo = RecordingFeedRepository()
    source = _source()
    envelopes = [_envelope(guid=f"guid-{index}") for index in range(500)]

    _poll_with_envelopes(repo, source, envelopes)

    lookup_calls = [
        call for call in repo.calls if call[0] == "lookup_existing_identities"
    ]
    bulk_calls = [call for call in repo.calls if call[0] == "bulk_insert_observations"]
    assert len(lookup_calls) == 1
    assert len(bulk_calls) == 1
    assert len(bulk_calls[0][2]["observations"]) == 500


class _ScheduledFeedSource:
    def __init__(
        self,
        *,
        backend: str,
        indexer_key: str,
        protocol: str = "torznab",
        enabled: bool = True,
        source_id: UUID | None = None,
        last_success_at: datetime | None = None,
        next_poll_at: datetime | None = None,
        consecutive_failures: int = 0,
    ) -> None:
        self.id = source_id or uuid4()
        self.backend = backend
        self.indexer_key = indexer_key
        self.protocol = protocol
        self.enabled = enabled
        self.last_success_at = last_success_at
        self.next_poll_at = next_poll_at
        self.consecutive_failures = consecutive_failures
        self.watermark_pub_date = None
        self.watermark_guid = None
        self.lease_owner: str | None = None
        self.lease_until: datetime | None = None


class SchedulingFeedRepository:
    """Stateful in-memory scheduler mirroring claim/hold/success rules."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.sources: list[_ScheduledFeedSource] = []
        self.calls: list[tuple[str, tuple, dict]] = []

    def _record(self, name: str, *args, **kwargs) -> None:
        self.calls.append((name, args, kwargs))

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)

    def add_source(self, **kwargs) -> _ScheduledFeedSource:
        stored = _ScheduledFeedSource(**kwargs)
        self.sources.append(stored)
        return stored

    async def upsert_source(self, **kwargs) -> None:
        self._record("upsert_source", kwargs=kwargs)
        key = (kwargs["backend"], kwargs["indexer_key"])
        for stored in self.sources:
            if (stored.backend, stored.indexer_key) == key:
                stored.protocol = kwargs["protocol"]
                stored.enabled = kwargs.get("enabled", True)
                return
        self.add_source(**kwargs)

    async def disable_sources_not_in(
        self, backend: str, indexer_keys: set[str]
    ) -> None:
        self._record("disable_sources_not_in", backend, indexer_keys)
        if not indexer_keys:
            for stored in self.sources:
                if stored.backend == backend:
                    stored.enabled = False
        else:
            for stored in self.sources:
                if stored.backend == backend and stored.indexer_key not in indexer_keys:
                    stored.enabled = False

    async def claim_source(self, lease_owner: str) -> FeedSourceClaim | None:
        self._record("claim_source", lease_owner)
        eligible = [
            source
            for source in self.sources
            if source.enabled
            and (source.lease_until is None or source.lease_until < self.now)
            and (source.next_poll_at is None or source.next_poll_at <= self.now)
        ]
        eligible.sort(
            key=lambda source: (
                source.next_poll_at is not None,
                source.next_poll_at or datetime.min.replace(tzinfo=UTC),
                source.last_success_at is not None,
                source.last_success_at or datetime.min.replace(tzinfo=UTC),
                str(source.id),
            )
        )
        if not eligible:
            return None
        picked = eligible[0]
        picked.lease_owner = lease_owner
        picked.lease_until = self.now + timedelta(seconds=120)
        return FeedSourceClaim(
            id=picked.id,
            backend=picked.backend,
            indexer_key=picked.indexer_key,
            protocol=picked.protocol,
            watermark_pub_date=picked.watermark_pub_date,
            watermark_guid=picked.watermark_guid,
            lease_owner=lease_owner,
        )

    async def record_poll_hold(
        self,
        source_id: UUID,
        *,
        lease_owner: str,
        reason: str,
        increment_failures: bool = True,
    ) -> bool:
        self._record(
            "record_poll_hold",
            source_id,
            lease_owner=lease_owner,
            reason=reason,
            increment_failures=increment_failures,
        )
        stored = next((s for s in self.sources if s.id == source_id), None)
        if stored is None or stored.lease_owner != lease_owner:
            return False
        failure_count = stored.consecutive_failures + (1 if increment_failures else 0)
        if increment_failures:
            stored.consecutive_failures += 1
        delay = poll_retry_backoff_seconds(
            failure_count if increment_failures else max(stored.consecutive_failures, 1)
        )
        stored.next_poll_at = self.now + timedelta(seconds=delay)
        stored.lease_owner = None
        stored.lease_until = None
        return True

    async def record_poll_success(
        self,
        source_id: UUID,
        *,
        lease_owner: str,
        watermark_pub_date: datetime | None,
        watermark_guid: str | None,
    ) -> bool:
        self._record(
            "record_poll_success",
            source_id,
            lease_owner=lease_owner,
            watermark_pub_date=watermark_pub_date,
            watermark_guid=watermark_guid,
        )
        stored = next((s for s in self.sources if s.id == source_id), None)
        if stored is None or stored.lease_owner != lease_owner:
            return False
        stored.consecutive_failures = 0
        stored.next_poll_at = self.now
        stored.last_success_at = self.now
        stored.watermark_pub_date = watermark_pub_date
        stored.watermark_guid = watermark_guid
        stored.lease_owner = None
        stored.lease_until = None
        return True

    async def release_lease(self, source_id: UUID, *, lease_owner: str) -> bool:
        self._record("release_lease", source_id, lease_owner=lease_owner)
        stored = next((s for s in self.sources if s.id == source_id), None)
        if stored is None or stored.lease_owner != lease_owner:
            return False
        stored.lease_owner = None
        stored.lease_until = None
        return True


def test_scheduling_repository_failed_source_yields_to_healthy_peer():
    now = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
    repo = SchedulingFeedRepository(now)
    failed = repo.add_source(
        backend="jackett",
        indexer_key="a",
        source_id=UUID("00000000-0000-0000-0000-000000000001"),
    )
    repo.add_source(
        backend="jackett",
        indexer_key="b",
        source_id=UUID("00000000-0000-0000-0000-000000000002"),
    )

    claim_a = _run(repo.claim_source("worker"))
    assert claim_a is not None
    assert claim_a.indexer_key == "a"
    _run(
        repo.record_poll_hold(
            failed.id,
            lease_owner="worker",
            reason="HTTP 503",
        )
    )
    assert failed.next_poll_at == now + timedelta(seconds=60)

    claim_b = _run(repo.claim_source("worker"))
    assert claim_b is not None
    assert claim_b.indexer_key == "b"

    claim_while_backing_off = _run(repo.claim_source("worker"))
    assert claim_while_backing_off is None

    repo.advance(60)
    claim_a_again = _run(repo.claim_source("worker"))
    assert claim_a_again is not None
    assert claim_a_again.indexer_key == "a"

    _run(
        repo.record_poll_success(
            failed.id,
            lease_owner="worker",
            watermark_pub_date=None,
            watermark_guid=None,
        )
    )
    assert failed.consecutive_failures == 0
    assert failed.next_poll_at == repo.now


def test_scheduling_repository_stale_lease_owner_does_not_mutate_source():
    now = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
    repo = SchedulingFeedRepository(now)
    source = repo.add_source(backend="jackett", indexer_key="a")
    _run(repo.claim_source("worker-a"))
    before = source.next_poll_at

    applied = _run(
        repo.record_poll_hold(
            source.id,
            lease_owner="stale-owner",
            reason="HTTP 503",
        )
    )
    assert applied is False
    assert source.lease_owner == "worker-a"
    assert source.next_poll_at == before


def test_sync_sources_reenable_does_not_clear_next_poll_at():
    now = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
    repo = SchedulingFeedRepository(now)
    held_until = now + timedelta(minutes=30)
    stored = repo.add_source(
        backend="jackett",
        indexer_key="live",
        enabled=False,
        next_poll_at=held_until,
        consecutive_failures=2,
    )
    svc = _service(repo)  # type: ignore[arg-type]

    with (
        patch(
            "miramedia.feeds.service.MiraMediaConfig",
            return_value=_feed_config(jackett_enabled=True),
        ),
        patch(
            "miramedia.feeds.service.jackett_feed_indexer_keys",
            return_value=["live"],
        ),
    ):
        _run(svc.sync_sources())

    assert stored.enabled is True
    assert stored.next_poll_at == held_until
    assert stored.consecutive_failures == 2
