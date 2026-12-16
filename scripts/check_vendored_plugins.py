"""Compare the vendored subtitle plugins with their upstream repository.

``miramedia/subtitles/plugins/vendored/<name>.py`` must be a byte-identical copy
of ``providers/<name>/provider.py`` at the commit recorded in that package's
``__init__.py`` (``UPSTREAM_REPOSITORY`` / ``UPSTREAM_COMMIT``). This script
checks two things through the GitHub API, using git blob hashes:

- integrity: every local file still equals the upstream file at the recorded
  commit (no local edits);
- drift: whether upstream's default branch has a different version.

Standard library only, so CI can run it without installing the app.

Exit codes: 0 in sync, 1 upstream has newer versions, 2 a local file differs
from the recorded commit, 3 the check could not run (network, API, config).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VENDORED_DIR = REPO_ROOT / "miramedia" / "subtitles" / "plugins" / "vendored"
GITHUB_API = "https://api.github.com"
_GITHUB_REPO_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?$")

EXIT_IN_SYNC = 0
EXIT_UPSTREAM_NEWER = 1
EXIT_LOCAL_MODIFIED = 2
EXIT_ERROR = 3

FetchJson = Callable[[str], object]


class CheckError(Exception):
    """The check could not complete (bad config, network or API error)."""


@dataclass(frozen=True)
class PluginStatus:
    name: str
    local_blob: str
    recorded_blob: str | None
    upstream_blob: str | None

    @property
    def locally_modified(self) -> bool:
        return self.local_blob != self.recorded_blob

    @property
    def upstream_changed(self) -> bool:
        return self.upstream_blob != self.recorded_blob


@dataclass(frozen=True)
class Report:
    repository: str
    recorded_commit: str
    upstream_branch: str
    upstream_commit: str
    plugins: tuple[PluginStatus, ...]

    @property
    def exit_code(self) -> int:
        if any(p.locally_modified for p in self.plugins):
            return EXIT_LOCAL_MODIFIED
        if any(p.upstream_changed for p in self.plugins):
            return EXIT_UPSTREAM_NEWER
        return EXIT_IN_SYNC


def git_blob_sha(data: bytes) -> str:
    """The SHA-1 git uses for a file's blob (``git hash-object``)."""
    return hashlib.sha1(
        b"blob %d\0" % len(data) + data, usedforsecurity=False
    ).hexdigest()


def read_upstream_pin(init_file: Path) -> tuple[str, str]:
    """Return ``(owner/repo, commit)`` from the vendored package's constants."""
    values: dict[str, str] = {}
    for node in ast.parse(init_file.read_text(encoding="utf-8")).body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            values[node.targets[0].id] = node.value.value
    url = values.get("UPSTREAM_REPOSITORY", "")
    commit = values.get("UPSTREAM_COMMIT", "")
    match = _GITHUB_REPO_URL.match(url)
    if not match or not re.fullmatch(r"[0-9a-f]{40}", commit):
        msg = f"{init_file} must set UPSTREAM_REPOSITORY (GitHub URL) and UPSTREAM_COMMIT (40-hex sha)"
        raise CheckError(msg)
    return match.group(1), commit


def local_plugin_blobs(vendored_dir: Path) -> dict[str, str]:
    """Blob hash of every vendored plugin, keyed by plugin name."""
    blobs = {
        path.stem: git_blob_sha(path.read_bytes())
        for path in sorted(vendored_dir.glob("*.py"))
        if path.name != "__init__.py"
    }
    if not blobs:
        msg = f"no vendored plugins found in {vendored_dir}"
        raise CheckError(msg)
    return blobs


def github_fetch_json(token: str | None = None) -> FetchJson:
    """GET a GitHub API URL and decode the JSON body."""

    def fetch(url: str) -> object:
        if not url.startswith(f"{GITHUB_API}/"):
            msg = f"refusing to fetch non-GitHub-API URL {url}"
            raise CheckError(msg)
        request = urllib.request.Request(  # noqa: S310 - https GitHub API URL checked above
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "miramedia-vendored-plugin-check",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return json.load(response)
        except (OSError, ValueError) as exc:
            msg = f"GitHub API request failed: {url}: {exc}"
            raise CheckError(msg) from exc

    return fetch


def provider_blobs_at(fetch: FetchJson, repository: str, ref: str) -> dict[str, str]:
    """Blob hash of every ``providers/<name>/provider.py`` at ``ref``."""
    tree = fetch(f"{GITHUB_API}/repos/{repository}/git/trees/{ref}?recursive=1")
    if not isinstance(tree, dict) or not isinstance(tree.get("tree"), list):
        msg = f"unexpected tree response for {repository}@{ref}"
        raise CheckError(msg)
    if tree.get("truncated"):
        msg = f"tree for {repository}@{ref} is truncated; cannot compare reliably"
        raise CheckError(msg)
    blobs: dict[str, str] = {}
    for entry in tree["tree"]:
        if not isinstance(entry, dict):
            continue
        match = re.fullmatch(
            r"providers/([\w-]+)/provider\.py", str(entry.get("path", ""))
        )
        if match and entry.get("type") == "blob":
            blobs[match.group(1)] = str(entry.get("sha", ""))
    return blobs


def default_branch_head(fetch: FetchJson, repository: str) -> tuple[str, str]:
    """``(branch, commit sha)`` of the upstream default branch."""
    repo = fetch(f"{GITHUB_API}/repos/{repository}")
    branch = repo.get("default_branch") if isinstance(repo, dict) else None
    if not isinstance(branch, str) or not branch:
        msg = f"cannot read the default branch of {repository}"
        raise CheckError(msg)
    commit = fetch(f"{GITHUB_API}/repos/{repository}/commits/{branch}")
    sha = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        msg = f"cannot read the head commit of {repository}@{branch}"
        raise CheckError(msg)
    return branch, sha


def build_report(fetch: FetchJson, vendored_dir: Path = VENDORED_DIR) -> Report:
    repository, recorded = read_upstream_pin(vendored_dir / "__init__.py")
    local = local_plugin_blobs(vendored_dir)
    branch, head = default_branch_head(fetch, repository)
    at_recorded = provider_blobs_at(fetch, repository, recorded)
    at_head = (
        at_recorded if head == recorded else provider_blobs_at(fetch, repository, head)
    )
    plugins = tuple(
        PluginStatus(
            name=name,
            local_blob=blob,
            recorded_blob=at_recorded.get(name),
            upstream_blob=at_head.get(name),
        )
        for name, blob in local.items()
    )
    return Report(repository, recorded, branch, head, plugins)


def render_markdown(report: Report) -> str:
    repo_url = f"https://github.com/{report.repository}"
    lines = [
        (
            f"Vendored subtitle plugins in `miramedia/subtitles/plugins/vendored/` compared with "
            f"[{report.repository}]({repo_url})."
        ),
        "",
        f"- Recorded commit: [`{report.recorded_commit[:7]}`]({repo_url}/commit/{report.recorded_commit})",
        (
            f"- Upstream `{report.upstream_branch}`: [`{report.upstream_commit[:7]}`]"
            f"({repo_url}/commit/{report.upstream_commit})"
        ),
    ]
    if report.upstream_commit != report.recorded_commit:
        lines.append(
            f"- Changes: [{report.recorded_commit[:7]}...{report.upstream_commit[:7]}]"
            f"({repo_url}/compare/{report.recorded_commit}...{report.upstream_commit})"
        )
    lines += ["", "| Plugin | Local copy | Upstream |", "|---|---|---|"]
    for plugin in report.plugins:
        if plugin.recorded_blob is None:
            local = "not at recorded commit"
        elif plugin.locally_modified:
            local = "**modified locally**"
        else:
            local = "matches recorded commit"
        if plugin.upstream_blob is None:
            upstream = "**removed upstream**"
        elif plugin.upstream_changed:
            upstream = "**newer version**"
        else:
            upstream = "unchanged"
        lines.append(f"| `{plugin.name}` | {local} | {upstream} |")
    lines += [
        "",
        {
            EXIT_IN_SYNC: "All vendored plugins match upstream.",
            EXIT_UPSTREAM_NEWER: "Upstream has newer versions. Review the changes, copy the files "
            "unchanged and update `UPSTREAM_COMMIT` in `vendored/__init__.py`.",
            EXIT_LOCAL_MODIFIED: "A vendored file was edited locally. Restore the upstream file; "
            "adapt behavior in `miramedia/subtitles/plugins/adapter.py` instead.",
        }[report.exit_code],
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--vendored-dir", type=Path, default=VENDORED_DIR)
    args = parser.parse_args(argv)
    fetch = github_fetch_json(os.environ.get("GITHUB_TOKEN") or None)
    try:
        report = build_report(fetch, args.vendored_dir)
    except CheckError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_ERROR
    sys.stdout.write(render_markdown(report))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
