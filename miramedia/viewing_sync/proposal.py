"""Proposal engine: compares external events with the local state. It writes nothing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from miramedia.playback.completion import below_noise_floor, is_completed
from miramedia.playback.schemas import PlaybackProgress, WatchState
from miramedia.viewing_sync.schemas import (
    ExternalViewingEvent,
    MediaMatchResult,
    ProposalAction,
    ViewingProposal,
)

_CLOCK_SKEW = timedelta(seconds=5)
_FUTURE_SKEW = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class LocalViewingSnapshot:
    progress: PlaybackProgress | None
    watch: WatchState | None

    @property
    def updated_at(self) -> datetime | None:
        times = [
            value
            for value in (
                self.progress.updated_at if self.progress is not None else None,
                self.watch.watched_at if self.watch is not None else None,
            )
            if value is not None
        ]
        return max(times, default=None)


def _parse_remote_at(remote_at: datetime | None) -> datetime | None:
    if remote_at is None:
        return None
    if remote_at.tzinfo is None:
        return remote_at.replace(tzinfo=UTC)
    return remote_at.astimezone(UTC)


def _remote_is_newer(
    remote_at: datetime | None,
    local_updated_at: datetime | None,
) -> bool:
    if local_updated_at is None:
        return True
    parsed = _parse_remote_at(remote_at)
    if parsed is None:
        # Without a date, the external state cannot replace local state.
        return False
    local = local_updated_at
    if local.tzinfo is None:
        local = local.replace(tzinfo=UTC)
    else:
        local = local.astimezone(UTC)
    return parsed > local + _CLOCK_SKEW


def remote_at_too_far_in_future(
    remote_at: datetime | None,
    *,
    now: datetime | None = None,
) -> bool:
    parsed = _parse_remote_at(remote_at)
    if parsed is None:
        return False
    reference = now if now is not None else datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    else:
        reference = reference.astimezone(UTC)
    return parsed > reference + _FUTURE_SKEW


def _clock_skew_quarantine(remote_at: datetime | None) -> bool:
    return remote_at_too_far_in_future(remote_at)


def build_proposal(
    event: ExternalViewingEvent,
    *,
    miramedia_user_id: UUID | None,
    match: MediaMatchResult,
    file_id: UUID | None,
    local: LocalViewingSnapshot,
    prior_digest: str | None = None,
) -> ViewingProposal:
    base = {
        "connector": event.connector,
        "connector_user_id": event.connector_user_id,
        "connector_item_id": event.connector_item_id,
        "miramedia_user_id": miramedia_user_id,
        "media_kind": match.media_kind,
        "media_id": match.media_id,
        "file_id": file_id,
        "match_confidence": match.confidence,
        "payload_digest": event.payload_digest,
        "position_ms": event.position_ms,
        "duration_ms": event.duration_ms,
        "remote_at": event.remote_at,
    }

    if _clock_skew_quarantine(event.remote_at):
        return ViewingProposal(
            action=ProposalAction.quarantine,
            reason="clock_skew",
            conflict_reason=None,
            completed=None,
            **base,
        )

    if local.watch is not None and local.watch.source == "manual":
        return ViewingProposal(
            action=ProposalAction.skip_manual,
            reason="manual_watch_state",
            conflict_reason="manual_precedence",
            completed=None,
            **base,
        )

    if prior_digest is not None and prior_digest == event.payload_digest:
        return ViewingProposal(
            action=ProposalAction.skip_no_op,
            reason="same_digest",
            conflict_reason=None,
            completed=None,
            **base,
        )

    completed = event.remote_played or (
        event.duration_ms > 0 and is_completed(event.position_ms, event.duration_ms)
    )

    # Jellyfin keeps position 0 after a start that stops early. This is not a sign
    # that the user marked the title as unplayed: that action removes the date too.
    if below_noise_floor(event.position_ms, completed=completed):
        return ViewingProposal(
            action=ProposalAction.skip_noise_floor,
            reason="below_noise_floor",
            conflict_reason=None,
            completed=completed,
            **base,
        )

    if completed and local.watch is not None and local.watch.watched:
        return ViewingProposal(
            action=ProposalAction.skip_no_op,
            reason="already_watched",
            conflict_reason=None,
            completed=True,
            **base,
        )

    if not _remote_is_newer(event.remote_at, local.updated_at):
        return ViewingProposal(
            action=ProposalAction.skip_local_newer,
            reason="local_newer",
            conflict_reason="local_precedence",
            completed=completed,
            **base,
        )

    if completed:
        return ViewingProposal(
            action=ProposalAction.set_derived_watched,
            reason="remote_completed",
            conflict_reason=None,
            completed=True,
            **base,
        )

    return ViewingProposal(
        action=ProposalAction.upsert_progress,
        reason="remote_in_progress",
        conflict_reason=None,
        completed=False,
        **base,
    )
