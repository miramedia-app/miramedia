from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from miramedia.prune.config import PruneConfig
from miramedia.prune.eligibility import (
    PruneCandidate,
    UserWatch,
    criteria_eligible,
    plan_prune,
)

NOW = datetime(2026, 1, 30, tzinfo=UTC)


def candidate(**changes) -> PruneCandidate:
    values = {
        "kind": "movie",
        "media_id": uuid4(),
        "show_id": None,
        "title": "Title",
        "library": "Default",
        "volume_path": "/movies",
        "size_bytes": 100,
        "imported_at": NOW - timedelta(days=200),
        "released_on": date(2020, 1, 1),
        "file_ids": (uuid4(),),
        "watches": (UserWatch(True, NOW - timedelta(days=45), 2),),
    }
    values.update(changes)
    values.setdefault("reclaimable_bytes", values["size_bytes"])
    return PruneCandidate(**values)


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(days=30), False),
        (timedelta(days=36, hours=23), False),
        (timedelta(days=37), True),
    ],
)
def test_added_days_applies_grace_after_threshold(
    age: timedelta, expected: bool
) -> None:
    imported_at = NOW - age
    item = candidate(imported_at=imported_at)
    policy = PruneConfig(added_days=30, grace_days=7, expiry_enabled=True)
    assert bool(plan_prune([item], policy, NOW, {}).selected) is expected
    matched, eligible_at = criteria_eligible(item, policy, NOW)
    assert matched is expected
    if expected:
        assert eligible_at == imported_at + timedelta(days=30)


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(days=30), False),
        (timedelta(days=36, hours=23), False),
        (timedelta(days=37), True),
    ],
)
def test_watched_days_applies_grace_after_threshold(
    age: timedelta, expected: bool
) -> None:
    watched_at = NOW - age
    item = candidate(watches=(UserWatch(True, watched_at, 2),))
    policy = PruneConfig(watched_days=30, grace_days=7, expiry_enabled=True)
    assert bool(plan_prune([item], policy, NOW, {}).selected) is expected
    matched, eligible_at = criteria_eligible(item, policy, NOW)
    assert matched is expected
    if expected:
        assert eligible_at == watched_at + timedelta(days=30)


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(days=30), False),
        (timedelta(days=36), False),
        (timedelta(days=37), True),
    ],
)
def test_released_days_applies_grace_after_threshold(
    age: timedelta, expected: bool
) -> None:
    released_on = (NOW - age).date()
    item = candidate(released_on=released_on)
    policy = PruneConfig(released_days=30, grace_days=7, expiry_enabled=True)
    assert bool(plan_prune([item], policy, NOW, {}).selected) is expected
    matched, eligible_at = criteria_eligible(item, policy, NOW)
    assert matched is expected
    if expected:
        release_midnight = datetime.combine(
            released_on, datetime.min.time(), tzinfo=UTC
        )
        assert eligible_at == release_midnight + timedelta(days=30)


def test_grace_zero_eligible_at_exact_threshold_instant() -> None:
    imported_at = NOW - timedelta(days=30)
    item = candidate(imported_at=imported_at)
    policy = PruneConfig(added_days=30, grace_days=0, expiry_enabled=True)
    assert plan_prune([item], policy, NOW, {}).selected == (item,)


def test_disabled_criterion_does_not_affect_eligibility_instant() -> None:
    item = candidate(imported_at=NOW - timedelta(days=40))
    policy = PruneConfig(added_days=30, grace_days=7, expiry_enabled=True)
    matched, eligible_at = criteria_eligible(item, policy, NOW)
    assert matched
    assert eligible_at == item.imported_at + timedelta(days=30)


def test_latest_criterion_instant_controls_multi_criteria_eligibility() -> None:
    imported_at = NOW - timedelta(days=200)
    released_on = (NOW - timedelta(days=10)).date()
    item = candidate(imported_at=imported_at, released_on=released_on)
    policy = PruneConfig(
        added_days=30, released_days=30, grace_days=7, expiry_enabled=True
    )
    assert not plan_prune([item], policy, NOW, {}).selected
    release_midnight = datetime.combine(released_on, datetime.min.time(), tzinfo=UTC)
    due_at = release_midnight + timedelta(days=30) + timedelta(days=7)
    assert plan_prune([item], policy, due_at, {}).selected == (item,)


def test_zero_criteria_is_safe_noop() -> None:
    plan = plan_prune([candidate()], PruneConfig(expiry_enabled=True), NOW, {})
    assert plan.eligible == ()
    assert plan.selected == ()


def test_watched_all_and_any_aggregation() -> None:
    item = candidate(
        watches=(
            UserWatch(True, NOW - timedelta(days=45), 2),
            UserWatch(False, None, 0),
        )
    )
    assert not plan_prune(
        [item], PruneConfig(watched_days=30, expiry_enabled=True), NOW, {}
    ).eligible
    assert plan_prune(
        [item],
        PruneConfig(watched_days=30, watched_by="any", expiry_enabled=True),
        NOW,
        {},
    ).eligible


def test_play_count_and_unknown_watch() -> None:
    item = candidate(watches=(UserWatch(True, NOW - timedelta(days=50), 1),))
    assert not plan_prune(
        [item], PruneConfig(play_count=2, expiry_enabled=True), NOW, {}
    ).eligible
    assert plan_prune(
        [candidate(watches=(UserWatch(True, NOW - timedelta(days=50), 2),))],
        PruneConfig(play_count=2, expiry_enabled=True),
        NOW,
        {},
    ).eligible
    unknown = candidate(watches=(UserWatch(False, None, 0),))
    assert not plan_prune(
        [unknown], PruneConfig(watched_days=30, expiry_enabled=True), NOW, {}
    ).eligible


def test_play_count_with_unknown_watch_time_is_not_eligible() -> None:
    item = candidate(
        imported_at=NOW - timedelta(days=200),
        watches=(UserWatch(True, None, 3),),
    )
    assert not plan_prune(
        [item], PruneConfig(play_count=3, expiry_enabled=True), NOW, {}
    ).eligible


def test_space_selection_is_volume_scoped_ranked_and_capped() -> None:
    gib = 1024**3
    items = [
        candidate(
            size_bytes=10 * gib, watches=(UserWatch(True, NOW - timedelta(days=90), 2),)
        ),
        candidate(
            size_bytes=40 * gib, watches=(UserWatch(True, NOW - timedelta(days=50), 2),)
        ),
        candidate(
            size_bytes=50 * gib, watches=(UserWatch(True, NOW - timedelta(days=45), 2),)
        ),
        candidate(volume_path="/other", size_bytes=100 * gib),
    ]
    policy = PruneConfig(
        watched_days=30,
        space_enabled=True,
        min_free_gb=20,
        target_free_gb=50,
    )
    selected = plan_prune(
        items, policy, NOW, {"/movies": 5 * gib, "/other": 100 * gib}
    ).selected
    assert [item.size_bytes for item in selected] == [10 * gib, 40 * gib]
    assert all(item.volume_path == "/movies" for item in selected)


def test_space_selection_skips_titles_that_cannot_reclaim_bytes() -> None:
    item = candidate(reclaimable_bytes=0)
    policy = PruneConfig(
        watched_days=30,
        space_enabled=True,
        min_free_gb=5,
        target_free_gb=10,
    )

    plan = plan_prune([item], policy, NOW, {"/movies": 1})

    assert plan.eligible == (item,)
    assert plan.selected == ()
    assert plan.bytes_by_volume == {}


def test_expiry_and_space_share_the_per_run_cap() -> None:
    plan = plan_prune(
        [candidate() for _ in range(3)],
        PruneConfig(
            watched_days=30,
            expiry_enabled=True,
            space_enabled=True,
            min_free_gb=20,
            target_free_gb=50,
            max_deletes_per_run=2,
        ),
        NOW,
        {"/movies": 1},
    )
    assert len(plan.selected) == 2


def test_hard_exclusions_and_grace() -> None:
    for field in (
        "prune_exempt",
        "torrent_in_flight",
        "recently_playing",
        "watchlisted",
        "is_latest_episode",
    ):
        item = candidate(
            kind="episode" if field == "is_latest_episode" else "movie", **{field: True}
        )
        assert not plan_prune(
            [item], PruneConfig(watched_days=30, expiry_enabled=True), NOW, {}
        ).eligible
    just_eligible = candidate(released_on=NOW.date() - timedelta(days=2))
    assert not plan_prune(
        [just_eligible],
        PruneConfig(released_days=1, grace_days=7, expiry_enabled=True),
        NOW,
        {},
    ).selected
    aged = candidate(released_on=NOW.date() - timedelta(days=8))
    assert plan_prune(
        [aged], PruneConfig(released_days=1, grace_days=7, expiry_enabled=True), NOW, {}
    ).selected


def test_missing_date_and_files_are_excluded() -> None:
    assert not plan_prune(
        [candidate(imported_at=None)],
        PruneConfig(added_days=1, expiry_enabled=True),
        NOW,
        {},
    ).eligible
    assert not plan_prune(
        [candidate(released_on=None)],
        PruneConfig(released_days=1, expiry_enabled=True),
        NOW,
        {},
    ).eligible
    assert not plan_prune(
        [candidate(size_bytes=0)],
        PruneConfig(watched_days=30, expiry_enabled=True),
        NOW,
        {},
    ).eligible


def test_space_trigger_selection_reclaims_to_target_not_just_minimum() -> None:
    gib = 1024**3
    items = [candidate(size_bytes=2 * gib) for _ in range(4)]
    plan = plan_prune(
        items,
        PruneConfig(
            space_enabled=True,
            min_free_gb=5,
            target_free_gb=9,
            watched_days=30,
            max_deletes_per_run=5,
        ),
        NOW,
        {"/movies": 1 * gib},
    )
    assert len(plan.selected) == 4


def test_space_selection_combines_folders_of_one_disk_only() -> None:
    gib = 1024**3
    first = candidate(volume_path="/disk/movies", size_bytes=5 * gib)
    same_disk = candidate(volume_path="/disk/shows", size_bytes=5 * gib)
    other_disk = candidate(volume_path="/other", size_bytes=5 * gib)
    policy = PruneConfig(
        watched_days=30,
        space_enabled=True,
        min_free_gb=8,
        target_free_gb=15,
    )
    free = {"/disk/movies": 5 * gib, "/disk/shows": 5 * gib, "/other": 9 * gib}
    disks = {
        "/disk/movies": "/disk/movies",
        "/disk/shows": "/disk/movies",
        "/other": "/other",
    }

    plan = plan_prune([first, same_disk, other_disk], policy, NOW, free, disks)

    assert set(plan.selected) == {first, same_disk}
    assert plan.bytes_by_volume == {"/disk/movies": 10 * gib}


def test_expiry_deletes_the_oldest_import_first() -> None:
    old = candidate(imported_at=NOW - timedelta(days=300))
    new = candidate(imported_at=NOW - timedelta(days=100))
    policy = PruneConfig(added_days=30, expiry_enabled=True, max_deletes_per_run=1)
    assert plan_prune([new, old], policy, NOW, {}).selected == (old,)


@pytest.mark.parametrize(("import_age", "expected"), [(1, False), (45, True)])
def test_a_new_copy_of_a_watched_title_gets_the_full_time(
    import_age: int, expected: bool
) -> None:
    item = candidate(
        imported_at=NOW - timedelta(days=import_age),
        watches=(UserWatch(True, NOW - timedelta(days=300), 1),),
    )
    policy = PruneConfig(watched_days=30, grace_days=7, expiry_enabled=True)
    assert bool(plan_prune([item], policy, NOW, {}).selected) is expected
