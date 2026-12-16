"""Offline tests for scripts/check_vendored_plugins.py (fake GitHub API)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_vendored_plugins as check

REPO = "owner/catalog"
RECORDED = "a" * 40
HEAD = "b" * 40
API = check.GITHUB_API


def _vendored(tmp_path: Path, files: dict[str, bytes], commit: str = RECORDED) -> Path:
    directory = tmp_path / "vendored"
    directory.mkdir()
    (directory / "__init__.py").write_text(
        f'"""Doc."""\n\nUPSTREAM_REPOSITORY = "https://github.com/{REPO}"\n'
        f'UPSTREAM_COMMIT = "{commit}"\n'
    )
    for name, data in files.items():
        (directory / f"{name}.py").write_bytes(data)
    return directory


def _tree(blobs: dict[str, str], *, truncated: bool = False) -> dict[str, object]:
    entries: list[dict[str, str]] = [
        {"path": "README.md", "type": "blob", "sha": "f" * 40}
    ]
    entries += [
        {"path": f"providers/{name}/provider.py", "type": "blob", "sha": sha}
        for name, sha in blobs.items()
    ]
    return {"tree": entries, "truncated": truncated}


def _fake_api(
    at_recorded: dict[str, str],
    at_head: dict[str, str],
    head: str = HEAD,
    *,
    truncated: bool = False,
) -> check.FetchJson:
    responses: dict[str, object] = {
        f"{API}/repos/{REPO}": {"default_branch": "main"},
        f"{API}/repos/{REPO}/commits/main": {"sha": head},
        f"{API}/repos/{REPO}/git/trees/{RECORDED}?recursive=1": _tree(at_recorded),
        f"{API}/repos/{REPO}/git/trees/{head}?recursive=1": _tree(
            at_head, truncated=truncated
        ),
    }

    def fetch(url: str) -> object:
        return responses[url]

    return fetch


def test_blob_sha_matches_git_hash_object() -> None:
    # Known `git hash-object` values: the empty blob and "hello\n".
    assert check.git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert check.git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_in_sync(tmp_path: Path) -> None:
    sha = check.git_blob_sha(b"plugin\n")
    vendored = _vendored(tmp_path, {"subf2m": b"plugin\n"})
    report = check.build_report(
        _fake_api({"subf2m": sha}, {"subf2m": sha}, head=RECORDED), vendored
    )
    assert report.exit_code == check.EXIT_IN_SYNC
    assert "All vendored plugins match upstream." in check.render_markdown(report)


def test_upstream_newer_links_the_comparison(tmp_path: Path) -> None:
    sha = check.git_blob_sha(b"plugin\n")
    vendored = _vendored(tmp_path, {"subf2m": b"plugin\n", "tvsubtitles": b"tv\n"})
    tv = check.git_blob_sha(b"tv\n")
    report = check.build_report(
        _fake_api(
            {"subf2m": sha, "tvsubtitles": tv}, {"subf2m": "c" * 40, "tvsubtitles": tv}
        ),
        vendored,
    )
    assert report.exit_code == check.EXIT_UPSTREAM_NEWER
    text = check.render_markdown(report)
    assert f"/compare/{RECORDED}...{HEAD}" in text
    assert "| `subf2m` | matches recorded commit | **newer version** |" in text
    assert "| `tvsubtitles` | matches recorded commit | unchanged |" in text


def test_local_edit_wins_over_drift(tmp_path: Path) -> None:
    vendored = _vendored(tmp_path, {"subf2m": b"edited locally\n"})
    report = check.build_report(
        _fake_api({"subf2m": check.git_blob_sha(b"plugin\n")}, {"subf2m": "c" * 40}),
        vendored,
    )
    assert report.exit_code == check.EXIT_LOCAL_MODIFIED
    assert "**modified locally**" in check.render_markdown(report)


def test_plugin_removed_upstream_counts_as_drift(tmp_path: Path) -> None:
    sha = check.git_blob_sha(b"plugin\n")
    vendored = _vendored(tmp_path, {"subf2m": b"plugin\n"})
    report = check.build_report(_fake_api({"subf2m": sha}, {}), vendored)
    assert report.exit_code == check.EXIT_UPSTREAM_NEWER
    assert "**removed upstream**" in check.render_markdown(report)


def test_truncated_tree_is_an_error(tmp_path: Path) -> None:
    sha = check.git_blob_sha(b"plugin\n")
    vendored = _vendored(tmp_path, {"subf2m": b"plugin\n"})
    with pytest.raises(check.CheckError, match="truncated"):
        check.build_report(
            _fake_api({"subf2m": sha}, {"subf2m": sha}, truncated=True), vendored
        )


def test_bad_pin_is_an_error(tmp_path: Path) -> None:
    vendored = _vendored(tmp_path, {"subf2m": b"plugin\n"}, commit="not-a-sha")
    with pytest.raises(check.CheckError, match="UPSTREAM_COMMIT"):
        check.build_report(_fake_api({}, {}), vendored)


def test_fetch_refuses_non_github_api_urls() -> None:
    with pytest.raises(check.CheckError, match="non-GitHub-API"):
        check.github_fetch_json()("https://example.com/repos/x")


def test_repository_pin_is_valid() -> None:
    repository, commit = check.read_upstream_pin(check.VENDORED_DIR / "__init__.py")
    assert repository == "LavX/bazarr-provider-catalog"
    assert len(commit) == 40
