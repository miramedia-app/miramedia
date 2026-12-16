"""Unit tests for the pure mirror-state logic (seeded vs user rules)."""

from __future__ import annotations

import pytest

from miramedia.indexers.mirror_state import (
    MirrorRuleError,
    apply_user_update,
    derive_available_urls,
    load_entries,
    mirrors_from_urls,
    reconcile_seeded,
)
from miramedia.indexers.schemas import MirrorEntry


def _m(url: str, *, enabled: bool = True, source: str = "seeded") -> MirrorEntry:
    return MirrorEntry(url=url, enabled=enabled, source=source)  # type: ignore[arg-type]


def test_derive_available_urls_keeps_enabled_in_order_deduped() -> None:
    mirrors = [
        _m("https://a"),
        _m("https://b", enabled=False),
        _m("https://c"),
        _m("https://a"),
    ]
    assert derive_available_urls(mirrors) == ["https://a", "https://c"]


def test_mirrors_from_urls_puts_active_first_all_enabled() -> None:
    mirrors = mirrors_from_urls(["https://b", "https://a"], "https://a", source="user")
    assert [m.url for m in mirrors] == ["https://a", "https://b"]
    assert all(m.enabled and m.source == "user" for m in mirrors)


def test_load_entries_backfills_from_available_urls() -> None:
    entries = load_entries(None, ["https://a", "https://b"], "https://a")
    assert [(m.url, m.source) for m in entries] == [
        ("https://a", "user"),
        ("https://b", "user"),
    ]


def test_reconcile_appends_new_seeded_and_preserves_disable_and_order() -> None:
    existing = [
        _m("https://b", enabled=False),  # user disabled + reordered
        _m("https://a"),
    ]
    result = reconcile_seeded(existing, ["https://a", "https://b", "https://c"])

    # order + enabled preserved for existing; new seeded appended enabled
    assert [(m.url, m.enabled, m.source) for m in result] == [
        ("https://b", False, "seeded"),
        ("https://a", True, "seeded"),
        ("https://c", True, "seeded"),
    ]
    # a disabled seeded mirror stays out of the live list
    assert derive_available_urls(result) == ["https://a", "https://c"]


def test_reconcile_reclassifies_dropped_code_mirror_as_user() -> None:
    existing = [_m("https://a"), _m("https://gone", source="seeded")]
    result = reconcile_seeded(existing, ["https://a"])
    by_url = {m.url: m for m in result}
    # dropped from code seed -> becomes deletable user mirror
    assert by_url["https://gone"].source == "user"


def test_apply_update_reorders_and_disables_seeded() -> None:
    existing = [_m("https://a"), _m("https://b")]
    incoming = [_m("https://b", enabled=False), _m("https://a")]
    result = apply_user_update(existing, incoming, "https://a")
    assert [(m.url, m.enabled) for m in result] == [
        ("https://b", False),
        ("https://a", True),
    ]


def test_apply_update_rejects_deleting_seeded() -> None:
    existing = [_m("https://a"), _m("https://b")]
    incoming = [_m("https://a")]  # dropped seeded b
    with pytest.raises(MirrorRuleError, match="seeded"):
        apply_user_update(existing, incoming, "https://a")


def test_apply_update_allows_deleting_user_mirror() -> None:
    existing = [_m("https://a"), _m("https://custom", source="user")]
    incoming = [_m("https://a")]
    result = apply_user_update(existing, incoming, "https://a")
    assert [m.url for m in result] == ["https://a"]


def test_apply_update_cannot_relabel_seeded_as_user_to_delete() -> None:
    existing = [_m("https://a"), _m("https://b", source="seeded")]
    # client lies that b is a user mirror, then drops it next call — but source
    # is authoritative from storage, so b stays seeded and dropping it fails.
    relabelled = apply_user_update(
        existing, [_m("https://a"), _m("https://b", source="user")], "https://a"
    )
    assert {m.url: m.source for m in relabelled}["https://b"] == "seeded"


def test_apply_update_requires_active_present_and_enabled() -> None:
    existing = [_m("https://a"), _m("https://b")]
    with pytest.raises(MirrorRuleError, match="active"):
        apply_user_update(
            existing, [_m("https://a", enabled=False), _m("https://b")], "https://a"
        )


def test_new_http_url_is_accepted_without_native_validation() -> None:
    result = apply_user_update(
        [], [_m("http://host/path", source="user")], "http://host/path"
    )
    assert result[0].url == "http://host/path"


@pytest.mark.parametrize(
    ("url", "error"),
    [
        ("http://host", "https:// address"),
        ("ftp://host", "https:// address"),
        ("https:///path", "https:// address"),
        ("https://host/path", "no path or query"),
        ("https://host:notaport", "invalid host or port"),
        ("https://host:65536", "invalid host or port"),
    ],
)
def test_new_invalid_native_mirror_is_rejected(url: str, error: str) -> None:
    with pytest.raises(MirrorRuleError, match=error):
        apply_user_update([], [_m(url, source="user")], url, validate_new_urls=True)


def test_new_credentials_rejected_without_echoing_password() -> None:
    with pytest.raises(MirrorRuleError) as exc_info:
        apply_user_update(
            [],
            [_m("https://user:secret@host", source="user")],
            "https://user:secret@host",
            validate_new_urls=True,
        )
    assert "secret" not in str(exc_info.value)


def test_valid_new_native_mirror_is_accepted() -> None:
    result = apply_user_update(
        [],
        [_m("https://new.example", source="user")],
        "https://new.example",
        validate_new_urls=True,
    )
    assert result[0].source == "user"


def test_existing_legacy_http_mirror_is_not_revalidated() -> None:
    existing = [_m("http://old.example", source="user")]
    result = apply_user_update(
        existing, existing, "http://old.example", validate_new_urls=True
    )
    assert result[0].url == "http://old.example"


def test_legacy_torznab_userinfo_is_case_sensitive() -> None:
    first = "http://User:Pass@Tracker.example:9117"
    second = "http://User:pass@Tracker.example:9117"
    existing = [_m(first, source="user")]

    result = apply_user_update(
        existing,
        [_m(first, source="user"), _m(second, source="user")],
        first,
    )

    assert [entry.url for entry in result] == [first, second]


def test_normalize_mirror_url_preserves_torznab_userinfo_and_path_case() -> None:
    from miramedia.indexers.mirror_state import normalize_mirror_url

    urls = [
        "http://User:Pass@Tracker.example:9117",
        "http://User:Pass@Tracker.example:9117/api/Case/",
        "http://User:Pass@Tracker.example:9117/api/Case/?Token=AbC",
    ]
    assert [normalize_mirror_url(url) for url in urls] == urls


def test_apply_update_dedupes_trailing_slash_variant() -> None:
    existing = [_m("https://a.example")]
    result = apply_user_update(
        existing,
        [_m("https://a.example"), _m("https://a.example/")],
        "https://a.example",
    )
    assert [(m.url, m.source) for m in result] == [("https://a.example", "seeded")]


def test_apply_update_normalizes_new_mirror_host_case_and_slash() -> None:
    result = apply_user_update(
        [],
        [_m("https://NEW.Example/", source="user")],
        "https://NEW.Example/",
        validate_new_urls=True,
    )
    assert [(m.url, m.source) for m in result] == [("https://new.example", "user")]


def test_apply_update_keeps_stored_urls_verbatim() -> None:
    existing = [_m("https://Old.Example/", source="user")]
    result = apply_user_update(existing, existing, "https://Old.Example/")
    assert result[0].url == "https://Old.Example/"


def test_apply_update_variant_of_seeded_does_not_delete_it() -> None:
    existing = [_m("https://a.example")]
    result = apply_user_update(
        existing, [_m("https://A.example/")], "https://A.example/"
    )
    assert [(m.url, m.source) for m in result] == [("https://a.example", "seeded")]


def test_apply_update_collapses_existing_normalized_duplicates() -> None:
    existing = [
        _m("https://b.example", source="user"),
        _m("https://b.example/", source="user"),
    ]
    result = apply_user_update(existing, existing, "https://b.example")
    assert len(result) == 1


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://A.Example/", "https://a.example"),
        ("https://a.example:443/", "https://a.example"),
        ("https://a.example:8443", "https://a.example:8443"),
        ("https://[2001:DB8::1]:443/", "https://[2001:db8::1]"),
        ("  https://a.example  ", "https://a.example"),
        ("https://a.example/path/", "https://a.example/path/"),
        ("https://a.example:bad", "https://a.example:bad"),
        ("not a url", "not a url"),
    ],
)
def test_normalize_mirror_url(url: str, expected: str) -> None:
    from miramedia.indexers.mirror_state import normalize_mirror_url

    assert normalize_mirror_url(url) == expected
