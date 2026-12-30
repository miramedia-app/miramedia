"""Release identity never needs a network request."""

import base64
from uuid import UUID, uuid4

import pytest

from miramedia.indexers.release_identity import (
    ReleaseGroups,
    dedupe_variants,
    group_results,
    public_btih,
)
from miramedia.indexers.schemas import IndexerQueryResult

HASH = "ab" * 20
MAGNET = f"magnet:?xt=urn:btih:{HASH}"


def result(url: str, **changes: object) -> IndexerQueryResult:
    item = IndexerQueryResult(
        title="Sintel.2010.1080p.x264",
        size=12345678,
        seeders=20,
        indexer="source",
        usenet=False,
        download_url=url,
        flags=[],
    )
    return item.model_copy(update=changes)


def test_tracker_parameters_do_not_change_identity() -> None:
    b32 = base64.b32encode(bytes.fromhex(HASH)).decode()
    a = "magnet:?xt=urn:btih:" + HASH.upper() + "&dn=First"
    b = "magnet:?xt=urn:btih:" + b32 + "&dn=Second"
    assert public_btih(a) == public_btih(b) == HASH
    assert public_btih(a + "&xt=urn:btih:" + HASH) == HASH
    assert public_btih(a + "&xt=urn:btih:" + "cd" * 20) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/a.torrent",
        "magnet:?xt=urn:btmh:1220" + "12" * 32,
        "magnet:?xt=urn:btih:" + "00" * 20,
        "magnet:?xt=urn:btih:" + "A" * 32,
        "magnet:?xt=urn:btih:aa",
        MAGNET + "&xt=urn:btih:bad",
        MAGNET + "&%78t=urn:btih:" + "de" * 20,
        MAGNET + "&dn=" + "x" * 17000,
        MAGNET + "&dn=x" * 200,
        MAGNET + "\x00",
    ],
)
def test_invalid_or_ambiguous_identity(url: str) -> None:
    assert public_btih(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "magnet:?xt=urn:btih:" + "0" * 40,
        "magnet:?xt=urn:btmh:1220" + "12" * 32,
        "magnet:?xt=urn:btih:broken",
        MAGNET + "&xt=urn:btih:" + "cd" * 20,
    ],
)
def test_unusable_magnets_never_become_download_actions(url):
    valid = result("https://example.invalid/unchecked.torrent")
    rows = [result(url), valid, result(MAGNET, usenet=True)]
    assert dedupe_variants(rows) == [valid]
    assert group_results(rows) == [valid]
    assert [item.id for item in ReleaseGroups().update(rows)] == [valid.id]


def test_parallel_requests_share_only_the_current_users_search_groups(monkeypatch):
    from miramedia.indexers import release_identity

    clock = 90_899
    scope = UUID(f"{clock * 1000:012x}71ab8c558a60efb0238b")
    user, media = uuid4(), uuid4()
    monkeypatch.setattr(release_identity.time, "time", lambda: clock)

    def requests(*, search=scope, principal=user, title=media, kind="show"):
        return ReleaseGroups.for_search(
            search_scope=search,
            user_id=principal,
            media_type=kind,
            media_id=title,
        )

    episode_one = requests()
    group_id = episode_one.preview_id(HASH)
    assert group_id is not None
    assert group_id not in {scope, user, media}
    # Queued episode requests can straddle a server key rotation.
    clock += 2
    pack = result(MAGNET + "&dn=pack")
    assert requests().update([pack])[0].group_id == group_id
    assert requests().preview_id("cd" * 20) != group_id
    assert requests(search=uuid4()).preview_id(HASH) != group_id
    assert requests(principal=uuid4()).preview_id(HASH) != group_id
    assert requests(title=uuid4()).preview_id(HASH) != group_id
    assert requests(kind="movie").preview_id(HASH) != group_id
    assert requests(search=None).preview_id(HASH) != requests(search=None).preview_id(
        HASH
    )
    clock += 3600
    assert requests().preview_id(HASH) != group_id
    assert episode_one.update([pack])[0].group_id == group_id


def test_grouping_keeps_a_complete_winning_result_in_either_order() -> None:
    first = result(MAGNET + "&dn=one", source_site_id=uuid4(), source_priority=10)
    other = result(
        MAGNET + "&dn=two",
        source_site_id=uuid4(),
        source_priority=20,
        flags=["private"],
    )
    for order in ([first, other], [other, first]):
        assert group_results(order) == [first]
    groups = ReleaseGroups()
    (previous,) = groups.update([other])
    (changed,) = groups.update([first])
    assert previous.group_id is not None
    assert changed.group_id == previous.group_id
    assert changed.id == first.id
    assert changed.download_url == first.download_url
    assert changed.flags == []
    assert changed.seeders == 20
    assert groups.update([other]) == []
    assert ReleaseGroups().update([first])[0].group_id != changed.group_id
    assert "source_site_id" not in changed.model_dump()
    assert "download_url" not in changed.model_dump()


def test_unknowns_are_source_specific_and_protocols_stay_distinct() -> None:
    a = result("https://example.invalid/one", source_site_id=uuid4())
    b = a.model_copy(update={"id": uuid4(), "source_site_id": uuid4()})
    c = a.model_copy(
        update={"id": uuid4(), "download_url": "https://example.invalid/two"}
    )
    records = [
        a,
        b,
        c,
        result(MAGNET),
        result(a.download_url, usenet=True, source_site_id=a.source_site_id),
    ]
    assert len(group_results([*records, a])) == len(records)


def test_dedupe_before_scoring_retains_conflicting_eligibility() -> None:
    a = result(MAGNET, source_site_id=uuid4())
    b = a.model_copy(update={"id": uuid4(), "title": "Wrong title"})
    c = a.model_copy(update={"id": uuid4(), "id_matched": True})
    d = a.model_copy(update={"id": uuid4(), "flags": ["private"]})
    assert dedupe_variants([a, b, c, d, a]) == [a, b, c, d]


def test_unstamped_sources_cannot_merge_on_a_display_name() -> None:
    url = "https://example.invalid/uncertain"
    a = result(url)
    b = result(url)
    assert group_results([a, b]) == [a, b]
    assert dedupe_variants([a, b]) == [a, b]
    a.source_backend = b.source_backend = "Prowlarr"
    assert len(group_results([a, b])) == 1


def test_safe_label_wins_over_an_executable_label_with_better_quality() -> None:
    good = result(MAGNET)
    flagged = result(MAGNET, title="Sintel.2010.2160p.exe", score=1000)
    for order in ([good, flagged], [flagged, good]):
        assert group_results(order) == [good]
