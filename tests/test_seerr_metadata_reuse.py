"""Seerr pull metadata reuse and per-pass lookup deduplication."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest

from miramedia.requests import sync
from miramedia.requests.backends.seerr import (
    SEERR_REQ_APPROVED,
    SEERR_REQ_PENDING,
    SeerrRequest,
    is_seerr_fallback_title,
)
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.sync import SeerrSyncService
from tests.fakes.services import run_async
from tests.test_seerr_sync import (
    FakeSeerrClient,
    SeerrSyncFakeRepository,
    _seerr_request,
)

pytestmark = pytest.mark.usefixtures("free_request_locks", "no_title_checks")


@pytest.fixture
def no_title_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    sync._CHECKED_TITLES.clear()
    monkeypatch.setattr(sync, "_MAX_TITLE_CHECKS", 0)


@dataclass
class CountingSeerrClient(FakeSeerrClient):
    resolve_calls: int = 0

    async def resolve_title_imdb(
        self, media_type: str, tmdb_id: int
    ) -> tuple[str, str | None]:
        self.resolve_calls += 1
        return await super().resolve_title_imdb(media_type, tmdb_id)


def test_pull_reuses_complete_local_metadata_without_detail_lookup() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="Cached Title",
            external_id="tt2222222",
            imdb_id="tt2222222",
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=555,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = CountingSeerrClient(
        requests=[
            _seerr_request(
                request_id=42,
                media_id=7,
                request_status=SEERR_REQ_APPROVED,
                imdb_id="tt2222222",
                tmdb_id=555,
            )
        ],
        title_imdb={("movie", 555): ("Remote Title", "tt2222222")},
    )

    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 1
    assert client.resolve_calls == 0
    row = repo.by_seerr_id[42]
    assert row.title == "Cached Title"
    assert row.imdb_id == "tt2222222"
    assert row.status == RequestStatus.approved


def test_pull_resolves_when_local_imdb_missing() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="Good Title",
            external_id="",
            imdb_id=None,
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=555,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = CountingSeerrClient(
        requests=[
            _seerr_request(request_id=42, tmdb_id=555, imdb_id=None),
        ],
        title_imdb={("movie", 555): ("Resolved", "tt9999999")},
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 1
    row = repo.by_seerr_id[42]
    assert row.title == "Resolved"
    assert row.imdb_id == "tt9999999"


def test_pull_resolves_when_local_title_is_fallback_placeholder() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="movie 555",
            external_id="tt2222222",
            imdb_id="tt2222222",
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=555,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = CountingSeerrClient(
        requests=[_seerr_request(request_id=42, tmdb_id=555)],
        title_imdb={("movie", 555): ("Real Title", "tt2222222")},
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 1
    assert repo.by_seerr_id[42].title == "Real Title"


def test_pull_resolves_when_tmdb_identity_changes() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="Old Movie",
            external_id="tt1111111",
            imdb_id="tt1111111",
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=100,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = CountingSeerrClient(
        requests=[_seerr_request(request_id=42, tmdb_id=200, imdb_id=None)],
        title_imdb={("movie", 200): ("New Movie", "tt2222222")},
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 1
    row = repo.by_seerr_id[42]
    assert row.title == "New Movie"
    assert row.tmdb_id == 200
    assert row.imdb_id == "tt2222222"


def test_pull_preserves_known_title_when_lookup_fails() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="Stable Title",
            external_id="",
            imdb_id=None,
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=555,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = CountingSeerrClient(
        requests=[_seerr_request(request_id=42, tmdb_id=555, imdb_id=None)],
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 1
    row = repo.by_seerr_id[42]
    assert row.title == "Stable Title"
    assert row.imdb_id is None


def test_pull_dedupes_metadata_lookup_within_one_pass() -> None:
    repo = SeerrSyncFakeRepository()
    requests = [
        _seerr_request(request_id=1, tmdb_id=500, imdb_id=None),
        _seerr_request(request_id=2, tmdb_id=500, imdb_id=None),
        _seerr_request(request_id=3, tmdb_id=500, imdb_id=None),
    ]
    client = CountingSeerrClient(
        requests=requests,
        title_imdb={("movie", 500): ("Shared", "tt5000000")},
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 1
    for req_id in (1, 2, 3):
        row = repo.by_seerr_id[req_id]
        assert row.title == "Shared"
        assert row.imdb_id == "tt5000000"


def test_pull_keeps_movie_and_tv_with_same_numeric_tmdb_distinct() -> None:
    repo = SeerrSyncFakeRepository()
    client = CountingSeerrClient(
        requests=[
            _seerr_request(request_id=1, media_type="movie", tmdb_id=42),
            _seerr_request(request_id=2, media_type="tv", tmdb_id=42),
        ],
        title_imdb={
            ("movie", 42): ("Movie Forty-Two", "tt1000001"),
            ("tv", 42): ("Show Forty-Two", "tt1000002"),
        },
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 2
    assert repo.by_seerr_id[1].title == "Movie Forty-Two"
    assert repo.by_seerr_id[2].title == "Show Forty-Two"


@dataclass
class StatefulDetailClient(FakeSeerrClient):
    """Counts metadata detail resolutions and can fail per identity once."""

    detail_calls: int = 0
    fail_keys: set[tuple[str, int]] = field(default_factory=set)
    pass_failures: dict[tuple[str, int], int] = field(default_factory=dict)

    async def resolve_title_imdb(
        self, media_type: str, tmdb_id: int
    ) -> tuple[str, str | None]:
        key = (media_type, tmdb_id)
        self.detail_calls += 1
        if key in self.fail_keys:
            self.pass_failures[key] = self.pass_failures.get(key, 0) + 1
            return (f"{media_type} {tmdb_id}", None)
        return await super().resolve_title_imdb(media_type, tmdb_id)


def test_pull_zero_detail_calls_for_many_complete_rows_with_status_updates() -> None:
    repo = SeerrSyncFakeRepository()
    remote: list[SeerrRequest] = []
    for index in range(100):
        request_id = index + 1
        tmdb_id = 10_000 + index
        repo.seed(
            MediaRequest(
                id=MediaRequestId(uuid.uuid4()),
                media_type=MediaType.movie,
                title=f"Title {index}",
                external_id=f"tt{index:07d}",
                imdb_id=f"tt{index:07d}",
                status=RequestStatus.pending,
                source=RequestSource.seerr,
                tmdb_id=tmdb_id,
                seerr_request_id=request_id,
                seerr_media_id=100 + index,
            )
        )
        remote.append(
            _seerr_request(
                request_id=request_id,
                media_id=100 + index,
                request_status=SEERR_REQ_APPROVED,
                tmdb_id=tmdb_id,
                imdb_id=f"tt{index:07d}",
            )
        )

    client = StatefulDetailClient(requests=remote)
    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 100
    assert client.detail_calls == 0
    assert repo.by_seerr_id[1].status == RequestStatus.approved
    assert repo.by_seerr_id[1].title == "Title 0"
    assert not is_seerr_fallback_title("movie", 10_000, repo.by_seerr_id[1].title)


def test_failed_metadata_lookup_retries_on_next_pull() -> None:
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="movie 777",
            external_id="",
            imdb_id=None,
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=777,
            seerr_request_id=9,
            seerr_media_id=70,
        )
    )
    client = StatefulDetailClient(
        requests=[_seerr_request(request_id=9, tmdb_id=777, imdb_id=None)],
        fail_keys={("movie", 777)},
    )

    run_async(SeerrSyncService(repo, client).pull())
    assert client.detail_calls == 1
    assert repo.by_seerr_id[9].title == "movie 777"

    client.fail_keys.clear()
    client.title_imdb = {("movie", 777): ("Recovered", "tt7777777")}
    run_async(SeerrSyncService(repo, client).pull())

    assert client.detail_calls == 2
    row = repo.by_seerr_id[9]
    assert row.title == "Recovered"
    assert row.imdb_id == "tt7777777"


def test_pull_still_applies_remote_status_with_pending_local_action_gate() -> None:
    """Metadata reuse must not block status reconciliation for existing rows."""
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=MediaRequestId(uuid.uuid4()),
            media_type=MediaType.movie,
            title="Local",
            external_id="tt1234567",
            imdb_id="tt1234567",
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=123,
            seerr_request_id=5,
            seerr_media_id=50,
        )
    )
    client = CountingSeerrClient(
        requests=[
            _seerr_request(
                request_id=5,
                media_id=50,
                request_status=SEERR_REQ_PENDING,
                media_status=1,
                tmdb_id=123,
                imdb_id="tt1234567",
            )
        ],
    )

    run_async(SeerrSyncService(repo, client).pull())

    assert client.resolve_calls == 0
    assert repo.by_seerr_id[5].status == RequestStatus.pending


def test_pull_gets_the_new_title_of_a_few_known_rows_one_time_a_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sync, "_MAX_TITLE_CHECKS", 2)
    repo = SeerrSyncFakeRepository()
    remote: list[SeerrRequest] = []
    for number in (1, 2, 3):
        repo.seed(
            MediaRequest(
                id=MediaRequestId(uuid.uuid4()),
                media_type=MediaType.movie,
                title=f"Old {number}",
                external_id=f"tt000000{number}",
                imdb_id=f"tt000000{number}",
                status=RequestStatus.approved,
                source=RequestSource.seerr,
                tmdb_id=number,
                seerr_request_id=number,
                seerr_media_id=number,
            )
        )
        remote.append(
            _seerr_request(
                request_id=number,
                media_id=number,
                request_status=SEERR_REQ_APPROVED,
                tmdb_id=number,
                imdb_id=None,
            )
        )
    client = CountingSeerrClient(
        requests=remote,
        title_imdb={("movie", number): (f"New {number}", None) for number in (1, 2, 3)},
    )

    def titles() -> list[str]:
        return [repo.by_seerr_id[number].title for number in (1, 2, 3)]

    service = SeerrSyncService(repo, client)
    run_async(service.pull())
    assert titles() == ["New 1", "New 2", "Old 3"]
    run_async(service.pull())
    assert titles() == ["New 1", "New 2", "New 3"]
    run_async(service.pull())
    assert client.resolve_calls == 3
    assert repo.by_seerr_id[1].imdb_id == "tt0000001"
