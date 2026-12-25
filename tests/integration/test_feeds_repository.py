"""Real-DB feed lease commit visibility and owner-safe finalize (Plan 439)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from miramedia.feeds.models import FeedItem, FeedSource
from miramedia.feeds.repository import FeedObservationInsert, FeedRepository
from miramedia.feeds.schemas import FeedDecision, FeedEnvelope
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.models import TorrentHistory
from miramedia.torrents.schemas import Quality
from tests.integration.builders import insert_movie_file

pytestmark = pytest.mark.integration


async def _seed_source(db) -> FeedSource:
    source = FeedSource(
        id=uuid.uuid4(),
        backend="jackett",
        indexer_key=f"idx-{uuid.uuid4().hex[:8]}",
        protocol="torznab",
        enabled=True,
    )
    db.add(source)
    await db.commit()
    return source


def test_committed_claim_excludes_second_worker(make_session, run_async) -> None:
    async def _run_test() -> None:
        setup = make_session()
        source = await _seed_source(setup)
        await setup.close()

        worker_a = make_session()
        repo_a = FeedRepository(worker_a)
        claim_a = await repo_a.claim_source("worker-a")
        assert claim_a is not None
        assert claim_a.id == source.id
        await worker_a.commit()

        worker_b = make_session()
        repo_b = FeedRepository(worker_b)
        claim_b = await repo_b.claim_source("worker-b")
        assert claim_b is None

        await worker_b.close()
        await worker_a.close()

    run_async(_run_test())


def test_stale_owner_cannot_release_or_finalize_after_reclaim(
    db, make_session, run_async
) -> None:
    async def _run_test() -> None:
        source = await _seed_source(db)
        repo = FeedRepository(db)
        claim_a = await repo.claim_source("worker-a")
        assert claim_a is not None
        await db.commit()

        await db.execute(
            update(FeedSource)
            .where(FeedSource.id == source.id)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()

        other = make_session()
        repo_b = FeedRepository(other)
        claim_b = await repo_b.claim_source("worker-b")
        assert claim_b is not None
        assert claim_b.id == source.id
        await other.commit()

        released = await repo.release_lease(source.id, lease_owner="worker-a")
        assert released is False

        finalized = await repo.record_poll_success(
            source.id,
            lease_owner="worker-a",
            watermark_pub_date=None,
            watermark_guid=None,
            next_poll_in=timedelta(minutes=7),
        )
        assert finalized is False

        row = await other.get(FeedSource, source.id)
        assert row is not None
        assert row.lease_owner == "worker-b"
        await other.close()

    run_async(_run_test())


def _observation(
    title: str,
    *,
    url: str,
    decision: FeedDecision = FeedDecision.unmatched,
    movie_id: uuid.UUID | None = None,
) -> FeedObservationInsert:
    return FeedObservationInsert(
        envelope=FeedEnvelope(
            result=IndexerQueryResult(
                title=title,
                download_url=url,
                seeders=3,
                flags=[],
                size=10,
                usenet=False,
                age=0,
                indexer="tracker",
            )
        ),
        download_url_redacted=url,
        bound_media_type="movie" if movie_id else None,
        bound_media_id=movie_id,
        decision=decision,
        score=70 if movie_id else None,
    )


def test_an_item_without_an_id_is_stored_one_time(db, run_async) -> None:
    async def _run_test() -> None:
        source = await _seed_source(db)
        repo = FeedRepository(db)
        # Longer than an index entry can be.
        url = "https://tracker.example/" + "a" * 5000
        first = await repo.bulk_insert_observations(
            source.id, [_observation("One", url=url)]
        )
        second = await repo.bulk_insert_observations(
            source.id, [_observation("Again", url=url), _observation("Two", url="b")]
        )
        assert len(first) == 1
        assert {identity.value for identity in second} == {"b"}

    run_async(_run_test())


def test_the_view_lists_matches_and_measures_the_lead(db, run_async) -> None:
    async def _run_test() -> None:
        source = await _seed_source(db)
        movie, _ = await insert_movie_file(db)
        waiting = uuid.uuid4()
        repo = FeedRepository(db)
        await repo.bulk_insert_observations(
            source.id,
            [
                _observation(
                    "Match 100% 1080p",
                    url="a",
                    decision=FeedDecision.would_grab,
                    movie_id=movie.id,
                ),
                _observation(
                    "Removed title",
                    url="b",
                    decision=FeedDecision.would_grab,
                    movie_id=waiting,
                ),
                _observation("Other", url="c"),
            ],
        )
        first_seen = datetime.now(UTC) - timedelta(hours=3)
        await db.execute(update(FeedItem).values(first_seen_at=first_seen))
        for created_at in (
            first_seen - timedelta(hours=1),
            first_seen + timedelta(minutes=30),
            first_seen + timedelta(minutes=90),
        ):
            db.add(
                TorrentHistory(
                    id=uuid.uuid4(),
                    title="download",
                    quality=Quality.hd,
                    media_type="movie",
                    media_id=movie.id,
                    created_at=created_at,
                )
            )
        await db.commit()

        assert await repo.count_decisions() == {"would_grab": 2, "unmatched": 1}
        matched, downloaded, lead = await repo.accuracy()
        assert (matched, downloaded) == (2, 1)
        assert lead == pytest.approx(30)

        items, total = await repo.list_items(
            decision=FeedDecision.would_grab,
            source_id=source.id,
            query="100%",
            offset=0,
            limit=10,
        )
        assert total == 1
        assert items[0].media_name == movie.name
        items, total = await repo.list_items(
            decision=FeedDecision.would_grab,
            source_id=None,
            query=None,
            offset=0,
            limit=1,
        )
        assert (len(items), total) == (1, 2)

    run_async(_run_test())
