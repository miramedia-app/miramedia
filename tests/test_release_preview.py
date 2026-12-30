"""DB-free scoped previews, in-flight updates and disconnect behavior."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sse_starlette.sse import ServerSentEvent

from miramedia.auth.db import User
from miramedia.indexers import catalog
from miramedia.indexers.catalog_models import ReleaseObservation
from miramedia.indexers.release_filters import ReleaseFilter
from miramedia.indexers.release_identity import ReleaseGroups
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.parsing import usenet_release_key
from miramedia.torrents.router import _release_filter, search_torrents_stream
from miramedia.torrents.schemas import MediaType
from miramedia.torrents.search_stream import (
    SearchStreamResultsChunk,
    TorrentSearchStreamOrchestrator,
)
from tests.fakes.repositories import FakeTorrentRepository, make_movie, make_show

HASH = "ab" * 20


def release(*, site=1, title="Sintel.2010.1080p.x264", info_hash=HASH, seeders=10):
    return IndexerQueryResult(
        title=title,
        seeders=seeders,
        size=1_500_000_000,
        flags=[],
        indexer=f"Source {site}",
        download_url=f"magnet:?xt=urn:btih:{info_hash}&dn=source{site}",
        usenet=False,
        age=1,
        source_priority=site,
        source_site_id=UUID(int=site),
        source_config_revision=3,
    )


def candidate(site=1, info_hash=HASH, seconds=60):
    return catalog.CatalogCandidate(
        release(site=site).model_copy(update={"download_url": ""}), info_hash, seconds
    )


def orchestrator(backend, *, show=None, local_filter=None):
    return TorrentSearchStreamOrchestrator(
        indexer_service=backend,
        media_obj=show or make_movie(name="Sintel", year=2010),
        media_type=MediaType.show if show else MediaType.movie,
        is_tv=show is not None,
        season_number=1 if show else None,
        episode_number=1 if show else None,
        query_override=None,
        quality=None,
        codec=None,
        local_filter=local_filter,
    )


def test_preview_has_one_opaque_key_and_no_action() -> None:
    rows = [candidate(1), candidate(2, seconds=30)]
    rows.extend(candidate(3, info_hash=f"{index:040x}") for index in range(1, 30))
    groups = ReleaseGroups()
    chunk = catalog.preview_chunk(rows, [row.result for row in rows], groups)
    assert len(chunk.results) == 20
    best = chunk.results[0]
    assert best.source_count == 2
    assert best.seen_seconds == 30
    assert (
        not {"id", "info_hash", "download_url", "source_site_id"}
        & best.model_dump().keys()
    )
    assert HASH not in chunk.model_dump_json()
    (updated,) = groups.update([release()])
    assert updated.group_id == best.group_id
    assert not catalog.preview_chunk(
        rows[:2], [r.result for r in rows[:2]], groups
    ).results


@pytest.mark.parametrize("media_type", ["movie", "show"])
def test_every_preview_rechecks_library_site_freshness_and_block_list(
    media_type,
) -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    media_id = uuid4()
    query = catalog._recent_query(media_type, media_id, now, "Animation").compile(
        dialect=postgresql.dialect()
    )
    sql = str(query)
    assert "JOIN indexer_site ON indexer_site.id = release_observation.site_id" in sql
    assert (
        "release_observation.source_config_revision = indexer_site.config_revision"
        in sql
    )
    assert "indexer_site.enabled IS true" in sql
    assert "indexer_site.is_preloaded IS true" in sql
    assert "indexer_site.api_key =" in sql
    assert "lower(torrent_block.info_hash) = release_observation.info_hash" in sql
    assert "NOT (EXISTS" in sql
    assert "skipped IS false" in sql
    assert "library =" in sql
    assert query.params["media_id_1"] == query.params["id_1"] == media_id
    assert query.params["library_1"] == "Animation"
    assert query.params["last_seen_1"] == now - timedelta(hours=24)
    assert query.params["last_seen_2"] == now
    assert query.params["site_type_1"] == "native"
    assert query.params["param_1"] == 200


def test_narrowing_show_visibility_excludes_episodes_and_season_packs() -> None:
    show = make_show(name="Sintel")
    stream = orchestrator(None, show=show)
    episode = release(title="Sintel.S01E01.1080p.x264")
    pack = release(title="Sintel.S01.1080p.x264")
    assert stream._visible_preview(episode)
    assert stream._visible_preview(pack)
    show.seasons[0].episodes[0].skipped = True
    assert not stream._visible_preview(episode)
    assert not stream._visible_preview(pack)
    show.seasons[0].episodes[0].skipped = False
    show.seasons[0].skipped = True
    assert not stream._visible_preview(episode)
    show.seasons.clear()
    assert not stream._visible_preview(pack)


@pytest.mark.anyio
async def test_age_and_file_names_rechecked_without_refreshing_observations(
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    last_seen = now - timedelta(hours=1)
    media_id = uuid4()
    row = ReleaseObservation(
        id=uuid4(),
        site_id=UUID(int=1),
        source_config_revision=3,
        media_type="movie",
        media_id=media_id,
        info_hash=HASH,
        title=release().title,
        size=12345,
        last_seen=last_seen,
        published_at=now - timedelta(days=5, hours=12),
        id_matched=False,
        payload_evidence={"video_basenames": ["bunny.mkv"]},
    )
    rows = [(row, "Source 1", 100)]

    class Session:
        async def execute(self, _query):
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def session():
        yield Session()

    cfg = SimpleNamespace(enabled=True, release_catalog=True, catalog_file_names=True)
    monkeypatch.setattr(
        catalog,
        "MiraMediaConfig",
        lambda: SimpleNamespace(indexers=SimpleNamespace(native=cfg)),
    )
    monkeypatch.setattr(catalog.database, "background_session", session)
    filters = ReleaseFilter(expression="bunny", fields="files")
    kwargs = {"media_type": "movie", "media_id": media_id, "local_filter": filters}
    (hit,) = await catalog.recent_candidates(library="Default", **kwargs)
    assert hit.result.age == 5
    assert hit.result.download_url == ""
    assert row.last_seen == last_seen
    live = release()
    stale = live.model_copy(update={"source_config_revision": 1})
    assert await catalog.filter_live([live, stale, release(site=2)], **kwargs) == [live]
    cfg.catalog_file_names = False
    assert await catalog.recent_candidates(library="Default", **kwargs) == []
    assert await catalog.filter_live([live], **kwargs) == []
    cfg.catalog_file_names = True
    rows.clear()
    assert await catalog.recent_candidates(library="Default", **kwargs) == []
    assert await catalog.filter_live([live], **kwargs) == []


@pytest.mark.anyio
async def test_live_stream_excludes_blocked_usenet_and_magnets_before_save(
    monkeypatch,
) -> None:
    nzb = release().model_copy(
        update={"usenet": True, "download_url": "https://example.org/a.nzb"}
    )
    allowed = release(site=2).model_copy(
        update={"usenet": True, "download_url": "https://example.org/b.nzb", "size": 42}
    )
    torrents = FakeTorrentRepository()
    torrents.blocked_hashes = {HASH, usenet_release_key(nzb.title, nzb.size)}
    saved = []

    @asynccontextmanager
    async def session():
        yield torrents.db

    async def save(_repo, rows):
        saved.extend(rows)

    monkeypatch.setattr(catalog.database, "background_session", session)
    monkeypatch.setattr(
        "miramedia.torrents.repository.TorrentRepository", lambda _: torrents
    )
    monkeypatch.setattr(
        "miramedia.indexers.repository.IndexerRepository.save_results", save
    )
    visible = await TorrentSearchStreamOrchestrator.persist_chunk(
        [release(), nzb, allowed]
    )
    assert visible == saved == [allowed]


@pytest.fixture
def stream_records(monkeypatch):
    persisted = []
    observed = []

    async def persist(rows):
        persisted.extend(item.id for item in rows)
        return rows

    async def record(rows, **_kwargs):
        observed.extend(item.source_site_id for item in rows)

    monkeypatch.setattr(catalog, "enabled", lambda: True)
    monkeypatch.setattr(catalog, "observe_live", record)
    monkeypatch.setattr(
        TorrentSearchStreamOrchestrator, "persist_chunk", staticmethod(persist)
    )
    return persisted, observed


@pytest.mark.anyio
@pytest.mark.parametrize("reverse", [True, False])
async def test_live_winner_is_deterministic_after_preview_and_separate_source_writes(
    monkeypatch, stream_records, reverse
) -> None:
    persisted, observed = stream_records
    allow_live = asyncio.Event()
    best, other = release(site=1), release(site=2)
    rejected = release(site=3, title="Another.Movie.2010.1080p.x264")

    class Search:
        async def search_movie(self, *, movie, on_partial):  # noqa: ARG002
            await allow_live.wait()
            for item in [rejected, *([best, other] if reverse else [other, best])]:
                on_partial(item.indexer, [item])
            return []

    async def recent(**_kwargs):
        return [candidate(1), candidate(2)]

    monkeypatch.setattr(catalog, "recent_candidates", recent)
    search = orchestrator(Search())
    events = search.stream()
    preview = await asyncio.wait_for(anext(events), timeout=1)
    assert isinstance(preview, catalog.ReleasePreviewChunk)
    assert preview.results[0].source_count == 2
    assert not persisted
    allow_live.set()
    live = []
    async for event in events:
        assert isinstance(event, SearchStreamResultsChunk)
        assert event.results[0].id in persisted
        assert event.results[0].group_id == preview.results[0].group_id
        live.extend(event.results)
    assert live[-1].id == best.id
    assert set(observed) == {best.source_site_id, other.source_site_id}
    assert rejected.id not in persisted
    assert search.abort.is_set()


@pytest.mark.anyio
async def test_hanging_preview_does_not_delay_live_and_disconnect_stops_both(
    monkeypatch, stream_records
) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()
    cancelled = asyncio.Event()
    pending = asyncio.Event()

    async def slow(**_kwargs):
        started.set()
        try:
            await pending.wait()
        finally:
            stopped.set()

    class Search:
        async def search_movie(self, *, movie, on_partial):  # noqa: ARG002
            await started.wait()
            on_partial("live", [release()])
            try:
                await pending.wait()
            finally:
                cancelled.set()

    monkeypatch.setattr(catalog, "recent_candidates", slow)
    stream = orchestrator(Search()).stream()
    first = await asyncio.wait_for(anext(stream), timeout=1)
    assert isinstance(first, SearchStreamResultsChunk)
    assert first.results[0].id in stream_records[0]
    assert not stopped.is_set()
    await stream.aclose()
    assert stopped.is_set()
    assert cancelled.is_set()


@pytest.mark.anyio
async def test_whole_show_fallback_shares_one_native_search_outcome(
    monkeypatch, stream_records
) -> None:
    from miramedia.indexers import health
    from miramedia.indexers.backends.native import NativeIndexer
    from miramedia.indexers.repository import IndexerRepository
    from miramedia.indexers.service import IndexerService
    from miramedia.indexers.sites.x1337 import X1337Site

    show = make_show(name="The Agency: Central Intelligence", year=2024)
    fallback = release(title="The Agency.2024.S01E01.1080p.x264")
    outcomes = []

    def search(query, category):
        return [fallback] if (query, category) == ("The Agency 2024", "tv") else []

    backend = NativeIndexer([])
    site = X1337Site()
    site.site_id = uuid4()
    monkeypatch.setattr(site, "search", search)
    backend.sites = [site]
    service = IndexerService(IndexerRepository(AsyncMock()))
    service.indexers = [backend]
    service._initialized = True
    monkeypatch.setattr(catalog, "enabled", lambda: False)
    monkeypatch.setattr(health, "emit", lambda _, event: outcomes.append(event.reason))
    stream = TorrentSearchStreamOrchestrator(
        indexer_service=service,
        media_obj=show,
        media_type=MediaType.show,
        is_tv=True,
        season_number=None,
        episode_number=None,
        query_override=None,
        quality=None,
        codec=None,
    )
    (chunk,) = [event async for event in stream.stream()]
    assert isinstance(chunk, SearchStreamResultsChunk)
    assert chunk.results[0].title == fallback.title
    assert stream_records[0] == [chunk.results[0].id]
    assert outcomes == ["results"]


@pytest.mark.anyio
async def test_parallel_episode_streams_share_a_pack_only_inside_one_search(
    monkeypatch, stream_records
):
    show = make_show(name="Sintel")
    user = User(id=uuid4(), is_superuser=True)
    scope = uuid4()

    async def search_episode(*, show, season_number, episode_number, on_partial):
        assert show.name == "Sintel"
        assert season_number == 1
        assert episode_number in {1, 2}
        on_partial("live", [release(title="Sintel.S01.1080p.x264")])

    async def run(episode, search_scope):
        response = await search_torrents_stream(
            request=MagicMock(),
            user=user,
            indexer_service=MagicMock(search_episode=search_episode),
            media_type=MediaType.show,
            media_id=show.id,
            show_service=MagicMock(get_show_by_id=AsyncMock(return_value=show)),
            movie_service=MagicMock(),
            season_number=1,
            episode_number=episode,
            search_scope=search_scope,
        )
        chunks = [
            event
            async for event in response.body_iterator
            if isinstance(event, ServerSentEvent) and event.event == "results"
        ]
        (event,) = chunks
        assert isinstance(event.data, str)
        (row,) = json.loads(event.data)["results"]
        assert HASH not in event.data
        return row

    monkeypatch.setattr(catalog, "enabled", lambda: False)
    a, b = await asyncio.gather(run(1, scope), run(2, scope))
    assert a["id"] != b["id"]
    assert a["group_id"] == b["group_id"]
    assert (await run(1, uuid4()))["group_id"] != a["group_id"]
    assert len(stream_records[0]) == 3


@pytest.mark.anyio
async def test_an_invalid_magnet_is_never_persisted_or_shown(
    monkeypatch, stream_records
):
    good = release()
    invalid = [
        release(site=2, info_hash="0" * 40),
        release(site=3, info_hash=HASH + "&xt=urn:btih:" + "cd" * 20),
    ]

    class Search:
        async def search_movie(self, *, movie, on_partial):  # noqa: ARG002
            on_partial("live", [*invalid, good])
            return []

    monkeypatch.setattr(catalog, "enabled", lambda: False)
    (chunk,) = [event async for event in orchestrator(Search()).stream()]
    assert stream_records[0] == [good.id]
    assert [row.id for row in chunk.results] == [good.id]


@pytest.mark.anyio
async def test_unsaved_rows_never_reach_the_stream(monkeypatch) -> None:
    class Search:
        async def search_movie(self, *, movie, on_partial):  # noqa: ARG002
            on_partial("live", [release()])
            return []

    async def fail(_rows):
        raise RuntimeError

    monkeypatch.setattr(catalog, "enabled", lambda: False)
    monkeypatch.setattr(
        TorrentSearchStreamOrchestrator, "persist_chunk", staticmethod(fail)
    )
    assert [item async for item in orchestrator(Search()).stream()] == []


@pytest.mark.anyio
async def test_local_expression_never_reaches_the_custom_provider(
    stream_records,
) -> None:
    raw_queries = []
    movie = make_movie(name="Sintel", year=2010)

    class Search:
        async def search(self, *, query, is_tv, on_partial):  # noqa: ARG002
            raw_queries.append(query)
            on_partial("live", [release(), release(site=2, info_hash="ac" * 20)])
            return []

    class Movies:
        async def get_movie_by_id(self, media_id):
            assert movie.id == media_id
            return movie

    async def run(text):
        response = await search_torrents_stream(
            request=MagicMock(),
            user=User(id=uuid4(), is_superuser=True),
            indexer_service=MagicMock(wraps=Search()),
            media_type=MediaType.movie,
            media_id=movie.id,
            show_service=MagicMock(),
            movie_service=MagicMock(wraps=Movies()),
            query_override="Sintel",
            local_filter=_release_filter(filter_text=text, filter_source="Source 1"),
        )
        return [event async for event in response.body_iterator]

    valid = await run("sintel -cam 1080p|720p")
    assert [event.event for event in valid] == ["results", "done"]
    assert len(json.loads(valid[0].data)["results"]) == 1
    invalid = await run("bad|")
    assert [event.event for event in invalid] == ["invalid_filter", "done"]
    assert "character 5" in json.loads(invalid[0].data)["message"]
    assert raw_queries == ["Sintel"]
    assert not stream_records[1]


@pytest.mark.anyio
async def test_repeat_callbacks_cannot_rescore_a_shared_result_or_fail_on_catalog_error(
    monkeypatch, stream_records
) -> None:
    shared = release()

    class Search:
        async def search_movie(self, *, movie, on_partial):  # noqa: ARG002
            on_partial("live", [shared])
            on_partial("live", [shared])
            return [shared]

    async def fail(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(catalog, "recent_candidates", fail)
    monkeypatch.setattr(catalog, "observe_live", fail)
    (event,) = [item async for item in orchestrator(Search()).stream()]
    assert event.results[0].id == shared.id == stream_records[0][0]
    assert shared.score == 0
    assert event.results[0].score > 0


@pytest.mark.anyio
async def test_manual_quality_selection_precedes_final_payload_grouping() -> None:
    from miramedia.torrents.router import search_torrents

    movie = make_movie(name="Sintel", year=2010)
    good = release()
    wrong = release(title="Sintel.2010.2160p.x264")

    class Movies:
        async def get_movie_by_id(self, media_id):
            assert media_id == movie.id
            return movie

        async def get_all_available_torrents_for_movie(
            self,
            *,
            movie,
            search_query_override,
            local_filter,
        ):
            assert search_query_override is None
            return await catalog.finalize_results(
                [wrong, good], movie, local_filter=local_filter, observe=False
            )

    rows = await search_torrents(
        media_id=movie.id,
        media_type=MediaType.movie,
        show_service=MagicMock(),
        movie_service=MagicMock(wraps=Movies()),
        quality=["1080p (Full HD)"],
    )
    assert rows == [good]
