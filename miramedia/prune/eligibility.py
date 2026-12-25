from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from miramedia.prune.config import PruneConfig


@dataclass(frozen=True)
class UserWatch:
    watched: bool
    watched_at: datetime | None
    play_count: int


@dataclass(frozen=True)
class PruneCandidate:
    kind: Literal["movie", "episode"]
    media_id: UUID
    show_id: UUID | None
    title: str
    library: str
    volume_path: str
    size_bytes: int
    imported_at: datetime | None
    released_on: date | None
    file_ids: tuple[UUID, ...]
    prune_exempt: bool = False
    torrent_in_flight: bool = False
    watchlisted: bool = False
    is_latest_episode: bool = False
    recently_playing: bool = False
    watches: tuple[UserWatch, ...] = ()
    reclaimable_bytes: int = 0


@dataclass(frozen=True)
class PrunePlan:
    eligible: tuple[PruneCandidate, ...]
    selected: tuple[PruneCandidate, ...]
    reasons: dict[UUID, str] = field(default_factory=dict)
    bytes_by_volume: dict[str, int] = field(default_factory=dict)


def hard_excluded(candidate: PruneCandidate, policy: PruneConfig) -> str | None:
    if candidate.prune_exempt:
        return "prune_exempt"
    if candidate.torrent_in_flight:
        return "torrent_in_flight"
    if candidate.recently_playing:
        return "recently_playing"
    if policy.protect_watchlisted and candidate.watchlisted:
        return "watchlisted"
    if (
        policy.keep_latest_episode
        and candidate.kind == "episode"
        and candidate.is_latest_episode
    ):
        return "latest_episode"
    if candidate.size_bytes <= 0:
        return "missing_file"
    if not candidate.file_ids:
        return "no_files"
    return None


def criteria_eligible(
    candidate: PruneCandidate, policy: PruneConfig, now: datetime
) -> tuple[bool, datetime | None]:
    instants: list[datetime] = []
    if policy.watched_days:
        matches = [
            watch for watch in candidate.watches if watch.watched and watch.watched_at
        ]
        if policy.watched_by == "all":
            if not candidate.watches or len(matches) != len(candidate.watches):
                return False, None
            instant = max(w.watched_at for w in matches if w.watched_at is not None)
        else:
            if not matches:
                return False, None
            instant = max(w.watched_at for w in matches if w.watched_at is not None)
        # A new copy of a watched title gets the full time again.
        if candidate.imported_at is not None:
            instant = max(instant, candidate.imported_at)
        if instant > now - timedelta(days=policy.watched_days):
            return False, None
        instants.append(instant + timedelta(days=policy.watched_days))
    if policy.play_count:
        if not candidate.watches:
            return False, None
        counts = [w.play_count for w in candidate.watches]
        count = max(counts) if policy.watched_by == "any" else min(counts)
        if count < policy.play_count:
            return False, None
        qualifying = [w for w in candidate.watches if w.play_count >= policy.play_count]
        if all(w.watched_at is None for w in qualifying):
            return False, None
        times = [w.watched_at or candidate.imported_at for w in qualifying]
        times = [instant for instant in times if instant is not None]
        if not times:
            return False, None
        instants.append(max(times) if policy.watched_by == "all" else min(times))
        if candidate.imported_at is not None:
            instants.append(candidate.imported_at)
    if policy.added_days:
        if candidate.imported_at is None or candidate.imported_at > now - timedelta(
            days=policy.added_days
        ):
            return False, None
        instants.append(candidate.imported_at + timedelta(days=policy.added_days))
    if policy.released_days:
        if (
            candidate.released_on is None
            or now.date() < candidate.released_on + timedelta(days=policy.released_days)
        ):
            return False, None
        instants.append(
            datetime.combine(candidate.released_on, datetime.min.time(), tzinfo=UTC)
            + timedelta(days=policy.released_days)
        )
    if not instants:
        return False, None
    # A title cannot match before its import, so a new copy gets the grace period.
    if candidate.imported_at is not None:
        instants.append(candidate.imported_at)
    eligible_at = max(instants)
    return (now >= eligible_at + timedelta(days=policy.grace_days), eligible_at)


def expiry_key(candidate: PruneCandidate) -> tuple[datetime, str]:
    return (
        candidate.imported_at or datetime.max.replace(tzinfo=UTC),
        str(candidate.media_id),
    )


def rank_key(candidate: PruneCandidate) -> tuple[datetime, datetime, int]:
    times = [w.watched_at for w in candidate.watches if w.watched_at]
    return (
        min(times) if times else datetime.max.replace(tzinfo=UTC),
        candidate.imported_at or datetime.max.replace(tzinfo=UTC),
        -candidate.reclaimable_bytes,
    )


def describe_reason(
    candidate: PruneCandidate, policy: PruneConfig, now: datetime
) -> str:
    reasons: list[str] = []
    watched = [w.watched_at for w in candidate.watches if w.watched and w.watched_at]
    if policy.watched_days and watched:
        reasons.append(f"watched {(now - max(watched)).days}d ago")
    if policy.play_count:
        reasons.append(
            f"played {max((w.play_count for w in candidate.watches), default=0)} times"
        )
    if policy.added_days and candidate.imported_at:
        reasons.append(f"added {(now - candidate.imported_at).days}d ago")
    if policy.released_days and candidate.released_on:
        reasons.append(f"released {(now.date() - candidate.released_on).days}d ago")
    return "; ".join(reasons) or "matches prune policy"


def plan_prune(
    candidates: list[PruneCandidate] | tuple[PruneCandidate, ...],
    policy: PruneConfig,
    now: datetime,
    volume_free_bytes: dict[str, int],
    disk_by_volume: dict[str, str] | None = None,
) -> PrunePlan:
    """Select titles; ``disk_by_volume`` maps library folders to one folder per disk."""
    disks = disk_by_volume or {}

    def disk_of(volume_path: str) -> str:
        return disks.get(volume_path, volume_path)

    eligible: list[PruneCandidate] = []
    reasons: dict[UUID, str] = {}
    for candidate in candidates:
        reason = hard_excluded(candidate, policy)
        if reason:
            continue
        matched, _eligible_at = criteria_eligible(candidate, policy, now)
        if matched:
            eligible.append(candidate)
            reasons[candidate.media_id] = describe_reason(candidate, policy, now)
    selected: list[PruneCandidate] = []
    cap = policy.max_deletes_per_run
    if policy.expiry_enabled:
        selected.extend(sorted(eligible, key=expiry_key)[:cap])
    freed: dict[str, int] = {}
    for item in selected:
        disk = disk_of(item.volume_path)
        freed[disk] = freed.get(disk, 0) + item.reclaimable_bytes
    if policy.space_enabled and len(selected) < cap:
        min_bytes = int(policy.min_free_gb * 1024**3)
        target_bytes = int(policy.target_free_gb * 1024**3)
        volumes = sorted(path for path in volume_free_bytes if disk_of(path) == path)
        for volume in volumes:
            free = volume_free_bytes[volume]
            if free >= min_bytes:
                continue
            candidates_on_volume = sorted(
                (
                    item
                    for item in eligible
                    if disk_of(item.volume_path) == volume
                    and item.reclaimable_bytes > 0
                    and item not in selected
                ),
                key=rank_key,
            )
            for item in candidates_on_volume:
                if free + freed.get(volume, 0) >= target_bytes or len(selected) >= cap:
                    break
                selected.append(item)
                freed[volume] = freed.get(volume, 0) + item.reclaimable_bytes
    return PrunePlan(tuple(eligible), tuple(selected), reasons, freed)
