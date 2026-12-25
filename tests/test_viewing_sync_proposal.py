"""DB-free proposal tests for viewing-state dry-run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from miramedia.playback.schemas import PlaybackProgress, WatchState
from miramedia.viewing_sync.proposal import (
    LocalViewingSnapshot,
    build_proposal,
    remote_at_too_far_in_future,
)
from miramedia.viewing_sync.schemas import (
    ExternalViewingEvent,
    MatchConfidence,
    MediaKind,
    MediaMatchResult,
    ProposalAction,
)


def _event(**overrides: object) -> ExternalViewingEvent:
    defaults: dict[str, object] = {
        "connector": "jellyfin",
        "connector_user_id": "jf-user",
        "connector_item_id": "jf-item",
        "media_kind": MediaKind.movie,
        "provider_ids": {"imdb": "tt123"},
        "season_number": None,
        "episode_number": None,
        "episode_number_end": None,
        "position_ms": 95_000,
        "duration_ms": 100_000,
        "remote_played": True,
        "remote_at": datetime.now(UTC),
        "payload_digest": "digest-1",
        "play_count": 1,
    }
    defaults.update(overrides)
    return ExternalViewingEvent(**defaults)  # type: ignore[arg-type]


def _match() -> MediaMatchResult:
    return MediaMatchResult(
        confidence=MatchConfidence.unique,
        media_kind=MediaKind.movie,
        media_id=uuid4(),
        candidate_ids=(uuid4(),),
    )


def test_manual_watch_state_skips_proposal() -> None:
    proposal = build_proposal(
        _event(),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(
            progress=None,
            watch=WatchState(
                media_kind="movie",
                media_id=uuid4(),
                watched=True,
                source="manual",
                watched_at=datetime.now(UTC),
            ),
        ),
    )
    assert proposal.action == ProposalAction.skip_manual


def test_same_digest_is_no_op() -> None:
    proposal = build_proposal(
        _event(payload_digest="same"),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
        prior_digest="same",
    )
    assert proposal.action == ProposalAction.skip_no_op


def test_noise_floor_skip() -> None:
    proposal = build_proposal(
        _event(
            position_ms=1_000, duration_ms=100_000, remote_played=False, play_count=0
        ),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action == ProposalAction.skip_noise_floor


def test_completed_threshold_proposes_derived_watched() -> None:
    proposal = build_proposal(
        _event(position_ms=95_000, duration_ms=100_000, remote_played=False),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action == ProposalAction.set_derived_watched
    assert proposal.completed is True


def test_local_newer_skips() -> None:
    now = datetime.now(UTC)
    proposal = build_proposal(
        _event(remote_at=now - timedelta(minutes=5)),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(
            progress=PlaybackProgress(
                file_id=uuid4(),
                media_kind="movie",
                position_ms=10_000,
                duration_ms=100_000,
                completed=False,
                updated_at=now,
            ),
            watch=None,
        ),
    )
    assert proposal.action == ProposalAction.skip_local_newer


def _progress(**overrides: object) -> PlaybackProgress:
    values: dict[str, object] = {
        "file_id": uuid4(),
        "media_kind": "movie",
        "position_ms": 10_000,
        "duration_ms": 100_000,
        "completed": False,
        "updated_at": datetime.now(UTC) - timedelta(hours=1),
    }
    return PlaybackProgress(**{**values, **overrides})  # type: ignore[arg-type]


def _propose(event: ExternalViewingEvent, **local: object) -> ProposalAction:
    snapshot = LocalViewingSnapshot(
        progress=local.get("progress"),  # type: ignore[arg-type]
        watch=local.get("watch"),  # type: ignore[arg-type]
    )
    return build_proposal(
        event,
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=snapshot,
    ).action


def test_start_that_stops_early_keeps_local_state() -> None:
    """Jellyfin keeps position 0 and a new date after a start of some seconds."""
    event = _event(
        position_ms=0,
        remote_played=False,
        play_count=2,
        remote_at=datetime.now(UTC),
    )
    assert _propose(event, progress=_progress()) == ProposalAction.skip_noise_floor


def test_event_without_a_date_does_not_replace_local_state() -> None:
    event = _event(position_ms=40_000, remote_played=False, remote_at=None)
    assert _propose(event, progress=_progress()) == ProposalAction.skip_local_newer


def test_newer_watched_date_wins_without_progress() -> None:
    watched_at = datetime.now(UTC)
    watch = WatchState(
        media_kind="movie",
        media_id=uuid4(),
        watched=True,
        source="derived",
        watched_at=watched_at,
    )
    event = _event(
        position_ms=40_000,
        remote_played=False,
        remote_at=watched_at - timedelta(hours=1),
    )
    assert _propose(event, watch=watch) == ProposalAction.skip_local_newer


def test_title_that_is_watched_needs_no_change() -> None:
    watch = WatchState(
        media_kind="movie",
        media_id=uuid4(),
        watched=True,
        source="derived",
        watched_at=datetime.now(UTC) - timedelta(days=9),
    )
    event = _event(remote_played=True, remote_at=datetime.now(UTC))
    assert _propose(event, watch=watch) == ProposalAction.skip_no_op


def test_remote_at_too_far_in_future_rejects_beyond_one_hour() -> None:
    now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
    within = now + timedelta(hours=1)
    beyond = now + timedelta(hours=1, seconds=1)
    assert remote_at_too_far_in_future(within, now=now) is False
    assert remote_at_too_far_in_future(beyond, now=now) is True


def test_remote_at_too_far_in_future_normalizes_naive_utc() -> None:
    now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
    naive_future = datetime(2026, 6, 15, 15, 0, 0)  # noqa: DTZ001
    assert remote_at_too_far_in_future(naive_future, now=now) is True


def test_remote_played_with_zero_position_proposes_derived_watched() -> None:
    proposal = build_proposal(
        _event(position_ms=0, duration_ms=100_000, remote_played=True, play_count=1),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action == ProposalAction.set_derived_watched
    assert proposal.completed is True


def test_remote_played_with_partial_position_proposes_derived_watched() -> None:
    proposal = build_proposal(
        _event(
            position_ms=25_000,
            duration_ms=100_000,
            remote_played=True,
            play_count=1,
        ),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action == ProposalAction.set_derived_watched
    assert proposal.completed is True


def test_incomplete_position_without_played_flag_stays_in_progress() -> None:
    proposal = build_proposal(
        _event(
            position_ms=10_000,
            duration_ms=100_000,
            remote_played=False,
            play_count=0,
        ),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action == ProposalAction.upsert_progress
    assert proposal.completed is False


def test_play_count_alone_does_not_mark_completed() -> None:
    proposal = build_proposal(
        _event(
            position_ms=0,
            duration_ms=100_000,
            remote_played=False,
            play_count=3,
        ),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.action != ProposalAction.set_derived_watched
    assert proposal.completed is False


def test_zero_duration_without_played_flag_stays_incomplete() -> None:
    proposal = build_proposal(
        _event(
            position_ms=0,
            duration_ms=0,
            remote_played=False,
            play_count=1,
        ),
        miramedia_user_id=uuid4(),
        match=_match(),
        file_id=uuid4(),
        local=LocalViewingSnapshot(progress=None, watch=None),
    )
    assert proposal.completed is False
    assert proposal.action != ProposalAction.set_derived_watched
