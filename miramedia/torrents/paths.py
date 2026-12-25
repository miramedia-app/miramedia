import logging
import ntpath
import os
import re
import time
import typing
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

from miramedia.config import MiraMediaConfig
from miramedia.exceptions import UnsafeTorrentTitleError
from miramedia.torrents.schemas import Torrent

# Characters a download client may drop from a directory name: non-printable
# ASCII plus the Windows-invalid set (the same set pathvalidate's default
# "universal" sanitize_filename removed).
_DIR_NAME_DROPPED_CHARS = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|]')
_DIR_NAME_MAX_BYTES = 255


def _sanitized_dir_name(title: str) -> str:
    """``title`` as a portable directory name, to find a client-sanitized folder.

    Drops the characters above, keeps at most 255 UTF-8 bytes, then strips
    leading spaces and trailing spaces and periods. Windows device names
    (``CON``, ``NUL`` ...) are left as is: no torrent title is one.
    """
    name = _DIR_NAME_DROPPED_CHARS.sub("", title)
    name = name.encode()[:_DIR_NAME_MAX_BYTES].decode(errors="ignore")
    name = name.lstrip(" ").rstrip(" ")
    return name if name in {".", ".."} else name.rstrip(" .")


log = logging.getLogger(__name__)


def resolve_within(root: Path, relative_path: str) -> Path | None:
    """Resolve ``relative_path`` against ``root``, refusing escapes.

    Returns the resolved path only if it stays inside ``root`` after
    symlink/".." resolution; returns ``None`` for absolute inputs, ``..``
    traversal, or symlinks pointing outside the root.
    """
    candidate = (root / relative_path).resolve()
    if not candidate.is_relative_to(root.resolve()):
        return None
    return candidate


_PATH_SEPARATORS = frozenset("/\\")
_RESERVED_LEAF_NAMES = frozenset({".", ".."})
_WINDOWS_DRIVE_ANCHOR_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_DEVICE_PREFIXES = ("\\\\.\\", "\\\\?\\", "//./", "//?/")
_WINDOWS_INVALID_LEAF_CHARS = frozenset('<>:"|?*')
_WINDOWS_RESERVED_BASE = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_APPLICATION_CONTROL_LEAF_NAMES = frozenset({".resume_data"})


def _has_disallowed_unicode_controls(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127 or 0x80 <= code <= 0x9F:
            return True
        if unicodedata.category(ch) == "Cc":
            return True
    return False


def _is_windows_reserved_leaf(leaf: str) -> bool:
    if hasattr(ntpath, "isreserved"):
        return bool(ntpath.isreserved(leaf))
    upper = leaf.upper()
    if upper in _WINDOWS_RESERVED_BASE:
        return True
    if "." in upper:
        return upper.split(".", 1)[0] in _WINDOWS_RESERVED_BASE
    return False


def _has_invalid_leaf_trailing_chars(leaf: str) -> bool:
    if leaf.endswith((".", " ")):
        return True
    stripped = leaf.strip()
    return bool(stripped) and all(ch == "." for ch in stripped)


class _TorrentRootsCfg(typing.Protocol):
    # Read-only members: the real config exposes ``effective_completed_path``
    # as a property, which a mutable protocol attribute would reject.
    @property
    def effective_completed_path(self) -> Path | str: ...

    @property
    def incomplete_torrent_path(self) -> str: ...

    @property
    def torrent_directory(self) -> Path | str: ...


def _configured_torrent_roots(cfg: _TorrentRootsCfg) -> list[Path]:
    roots = [Path(cfg.effective_completed_path)]
    incomplete = (cfg.incomplete_torrent_path or "").strip()
    if incomplete:
        roots.append(Path(incomplete))
    return roots


def _application_control_dir_paths(cfg: _TorrentRootsCfg) -> list[Path]:
    return [
        Path(cfg.torrent_directory) / name for name in _APPLICATION_CONTROL_LEAF_NAMES
    ]


def _has_windows_path_anchor(title: str) -> bool:
    """True when *title* carries a Windows drive, UNC, or device anchor."""
    if PureWindowsPath(title).is_absolute():
        return True
    if _WINDOWS_DRIVE_ANCHOR_RE.match(title):
        return True
    if title.startswith("\\\\"):
        return True
    return title.startswith(_WINDOWS_DEVICE_PREFIXES)


def _strict_descendant_under_root(
    root: Path,
    leaf: str,
    *,
    forbid_leaf_symlink: bool,
) -> Path:
    """Return *root/leaf* only when it is a strict descendant of *root*."""
    root_resolved = root.resolve()
    candidate = root / leaf

    if forbid_leaf_symlink and candidate.is_symlink():
        reason = "Torrent title path is a symlink"
        raise UnsafeTorrentTitleError(reason)

    try:
        resolved = candidate.resolve()
    except OSError as exc:
        reason = "Torrent title path is not accessible under the torrent root"
        raise UnsafeTorrentTitleError(reason) from exc

    if resolved == root_resolved:
        reason = "Torrent title resolves to the torrent root directory"
        raise UnsafeTorrentTitleError(reason)
    if not resolved.is_relative_to(root_resolved):
        reason = "Torrent title cannot be contained under the torrent root"
        raise UnsafeTorrentTitleError(reason)

    return resolved


def _is_safe_deletion_target(
    path: Path,
    roots: list[Path],
    *,
    forbidden: list[Path] | None = None,
) -> bool:
    """Return True when *path* is a strict descendant of a root, never a root itself."""
    if path.is_symlink():
        return False
    try:
        resolved = path.resolve()
    except OSError:
        return False

    root_resolved = [root.resolve() for root in roots]
    protected = set(root_resolved)
    if forbidden:
        protected.update(item.resolve() for item in forbidden)

    if resolved in protected:
        return False

    return any(
        resolved.is_relative_to(root_item) and resolved != root_item
        for root_item in root_resolved
    )


def torrent_title_path_component(title: str) -> str:
    """Return *title* as a safe single filesystem path component.

    Security boundary: every torrent-title-derived directory join must go
    through this helper. The display title stored in the database is never
    modified. Path separators, reserved names, and traversal are rejected;
    Windows-invalid filename characters (``:<>\"|?*``) are stripped so
    ordinary release titles like ``Movie: Subtitle`` still download.
    """
    reason: str | None = None
    if not title or not title.strip():
        reason = "Torrent title is empty"
    elif _has_disallowed_unicode_controls(title):
        reason = f"Torrent title contains control characters: {title!r}"
    elif any(sep in title for sep in _PATH_SEPARATORS):
        reason = f"Torrent title contains a path separator: {title!r}"
    elif PurePosixPath(title).is_absolute():
        reason = f"Torrent title is an absolute path: {title!r}"
    elif _has_windows_path_anchor(title):
        reason = f"Torrent title has a Windows path anchor: {title!r}"
    elif title.casefold() in {n.casefold() for n in _APPLICATION_CONTROL_LEAF_NAMES}:
        reason = f"Torrent title is a reserved application directory name: {title!r}"
    elif title in _RESERVED_LEAF_NAMES:
        reason = f"Torrent title is not a valid directory name: {title!r}"
    else:
        for part in PurePosixPath(title).parts:
            if part in _RESERVED_LEAF_NAMES:
                reason = f"Torrent title contains a reserved path segment: {title!r}"
                break

    if reason is not None:
        raise UnsafeTorrentTitleError(reason)

    if any(ch in _WINDOWS_INVALID_LEAF_CHARS for ch in title):
        # Strip before the reserved-device check: Python 3.13's
        # ``ntpath.isreserved`` treats ``:`` as reserved, which would
        # otherwise reject ordinary titles like ``Movie: Subtitle``.
        title = "".join(ch for ch in title if ch not in _WINDOWS_INVALID_LEAF_CHARS)
        title = " ".join(title.split())
        if not title:
            reason = "Torrent title is empty after removing invalid filename characters"
            raise UnsafeTorrentTitleError(reason)

    if _has_invalid_leaf_trailing_chars(title):
        reason = f"Torrent title has invalid trailing characters: {title!r}"
        raise UnsafeTorrentTitleError(reason)
    if title.casefold() in {n.casefold() for n in _APPLICATION_CONTROL_LEAF_NAMES}:
        reason = f"Torrent title is a reserved application directory name: {title!r}"
        raise UnsafeTorrentTitleError(reason)
    if _is_windows_reserved_leaf(title):
        reason = f"Torrent title is a reserved Windows device name: {title!r}"
        raise UnsafeTorrentTitleError(reason)
    if title in _RESERVED_LEAF_NAMES:
        reason = f"Torrent title is not a valid directory name: {title!r}"
        raise UnsafeTorrentTitleError(reason)

    return title


def torrent_dir_under_root(root: Path, title: str) -> Path:
    """Resolve a torrent title to a directory path guaranteed under *root*."""
    leaf = torrent_title_path_component(title)
    return _strict_descendant_under_root(root, leaf, forbid_leaf_symlink=True)


def torrent_deletion_dir_under_root(root: Path, title: str) -> Path:
    """Like :func:`torrent_dir_under_root` but rejects title-leaf symlinks."""
    return torrent_dir_under_root(root, title)


def torrent_sidecar_under_root(root: Path, title: str) -> Path:
    """Return a contained ``.torrent`` sidecar path for *title* under *root*."""
    leaf = torrent_title_path_component(title)
    return _strict_descendant_under_root(
        root, f"{leaf}.torrent", forbid_leaf_symlink=True
    )


def _lookup_dir_if_present(root: Path, leaf: str) -> Path | None:
    """Return a contained, non-symlink directory only when it exists under *root*."""
    if leaf.casefold() in {n.casefold() for n in _APPLICATION_CONTROL_LEAF_NAMES}:
        return None
    try:
        safe_leaf = torrent_title_path_component(leaf)
    except UnsafeTorrentTitleError:
        return None
    candidate = root / safe_leaf
    if candidate.is_symlink() or not candidate.exists() or not candidate.is_dir():
        return None
    try:
        return _strict_descendant_under_root(root, safe_leaf, forbid_leaf_symlink=True)
    except UnsafeTorrentTitleError:
        return None


def exact_save_dirs_for_title(title: str) -> list[Path]:
    """Exact title-derived save paths used when the torrent was created.

    These are not proof of payload ownership for destructive cleanup — callers
    may only ``rmdir()`` them when empty after libtorrent removed files.
    """
    cfg = MiraMediaConfig().misc
    dirs: list[Path] = []
    for root in _configured_torrent_roots(cfg):
        try:
            dirs.append(torrent_dir_under_root(root, title))
        except UnsafeTorrentTitleError:
            continue
    return dirs


def completed_dir_for_title(title: str) -> Path | None:
    """The folder of exactly this title in the completed root, when it exists."""
    root = Path(MiraMediaConfig().misc.effective_completed_path)
    try:
        folder = torrent_dir_under_root(root, title)
    except UnsafeTorrentTitleError:
        return None
    return folder if folder.is_dir() else None


def _deterministic_lookup_fallback(root: Path, title: str) -> Path:
    """Return a non-symlink lookup path, using a literal join when absent."""
    safe_leaf = torrent_title_path_component(title)
    candidate = root / safe_leaf
    if candidate.is_symlink():
        reason = "Torrent title path is a symlink"
        raise UnsafeTorrentTitleError(reason)
    if candidate.exists():
        return _strict_descendant_under_root(root, safe_leaf, forbid_leaf_symlink=True)
    return candidate


def _dir_contains_file(path: Path) -> bool:
    """True when *path* holds at least one regular file at any depth.

    Leftover empty directories are the norm after a delete or after
    libtorrent's asynchronous ``move_storage``; they must never win a
    title-to-directory lookup over the directory that actually holds the
    payload.
    """
    try:
        for _dirpath, _dirnames, filenames in os.walk(path):
            if filenames:
                return True
    except OSError:
        return False
    return False


def _resolve_dir_in_root(
    root: Path, torrent: Torrent, *, require_files: bool
) -> Path | None:
    """Resolve *torrent* to a directory under *root*, exact → sanitized → fuzzy."""

    def accept(candidate: Path | None) -> Path | None:
        if candidate is None:
            return None
        if require_files and not _dir_contains_file(candidate):
            return None
        return candidate

    leaf = torrent_title_path_component(torrent.title)
    primary = accept(_lookup_dir_if_present(root, leaf))
    if primary is not None:
        return primary

    sanitized = _sanitized_dir_name(torrent.title)
    if sanitized and sanitized != torrent.title:
        sanitized_match = accept(_lookup_dir_if_present(root, sanitized))
        if sanitized_match is not None:
            return sanitized_match

    title_words = _torrent_dir_words(torrent.title)
    title_disc = _dir_discriminators(torrent.title)
    if not title_words or not root.exists():
        return None

    best: tuple[float, Path] | None = None
    try:
        children = list(root.iterdir())
    except OSError:
        children = []
    for child in children:
        if not child.is_dir():
            continue
        child_disc = _dir_discriminators(child.name)
        if title_disc and child_disc and title_disc.isdisjoint(child_disc):
            continue
        child_words = _torrent_dir_words(child.name)
        if not child_words:
            continue
        overlap = title_words & child_words
        if not overlap:
            continue
        accepted = accept(_lookup_dir_if_present(root, child.name))
        if accepted is None:
            continue
        score = len(overlap) / len(title_words)
        if best is None or score > best[0]:
            best = (score, accepted)
    if best is not None and best[0] >= 0.6:
        log.debug(
            "Resolved torrent %r to on-disk dir %s (overlap %.0f%%)",
            torrent.title,
            best[1],
            best[0] * 100,
        )
        return best[1]
    return None


def get_torrent_filepath(torrent: Torrent) -> Path:
    """Resolve the on-disk directory holding a torrent's *completed* files.

    libtorrent / qBittorrent / Transmission save files under the .torrent's
    ``info.name``, which often differs from the indexer-reported
    ``torrent.title`` (the latter omits / adds release-group qualifiers).
    The naive ``<completed>/<title>`` join misses those cases entirely and
    every downstream "no video file" import error traces back here.

    Resolution order:
    1. ``<completed>/<title>`` if it already exists.
    2. ``<completed>/<sanitized title>`` (typical filesystem-safe variant).
    3. A fuzzy scan of ``<completed>`` for the directory whose normalized
       name shares the largest word overlap with the torrent title.

    Only the completed root is searched: a download still living in the
    incomplete root is not importable, and the download client is responsible
    for moving it. A first pass accepts only directories that actually
    contain files, so a stale empty leftover from an earlier download of the
    same release can never shadow the real payload directory. Falls back to
    ``<completed>/<title>`` (which may not exist) so callers still get a
    deterministic path they can mkdir-on / report on.
    """
    completed = Path(MiraMediaConfig().misc.effective_completed_path)

    for require_files in (True, False):
        match = _resolve_dir_in_root(completed, torrent, require_files=require_files)
        if match is not None:
            return match

    return _deterministic_lookup_fallback(completed, torrent.title)


_TORRENT_NORMALIZE_RE = re.compile(r"[._\-\s]+")
_TORRENT_NOISE_WORDS = {
    "1080p",
    "2160p",
    "720p",
    "480p",
    "uhd",
    "hdr",
    "bluray",
    "bdrip",
    "web",
    "webdl",
    "webrip",
    "hdtv",
    "dvdrip",
    "brrip",
    "x264",
    "x265",
    "h264",
    "h265",
    "hevc",
    "aac",
    "ac3",
    "dts",
    "atmos",
    "10bit",
    "remux",
}


def _torrent_dir_words(name: str) -> set[str]:
    """Lowercase token set for fuzzy dir matching, with quality / codec noise
    stripped so the comparison is driven by the real title words."""
    cleaned = _TORRENT_NORMALIZE_RE.sub(" ", name)
    return {
        w.lower()
        for w in cleaned.split()
        if w and w.lower() not in _TORRENT_NOISE_WORDS
    }


_DISCRIMINATOR_RE = re.compile(
    r"(?:s(\d{1,2})e\d{1,3})|(?:\bs(\d{1,2})\b)|(\b(?:19|20)\d{2}\b)",
    re.IGNORECASE,
)


def _dir_discriminators(name: str) -> set[str]:
    """Identity tokens that distinguish one release from a *similar* sibling:
    the season marker (``s06``) and any release year (``2026``).

    Title word overlap alone can't tell ``Greys.Anatomy.S06`` from
    ``Greys.Anatomy.S09`` (only the season differs) or a show
    (``...Circus.S01E04``) from the same-franchise movie
    (``...Circus.The.Last.Act.2026``) — every other word matches. Callers use
    these to refuse a fuzzy match whose discriminators *conflict* with the
    target's, so a torrent never resolves onto a different season's / a
    different work's on-disk directory.
    """
    out: set[str] = set()
    for sxxexx, sxx, year in _DISCRIMINATOR_RE.findall(name):
        season = sxxexx or sxx
        if season:
            out.add(f"s{int(season):02d}")
        if year:
            out.add(year)
    return out


def rmdir_empty_tree(path: Path) -> bool:
    """``rmdir`` *path* and its subdirectories when the tree holds no files.

    Only ``rmdir`` is ever called: a tree containing any file, or any symlink,
    is left completely untouched. Callers must have already checked *path*
    with :func:`_is_safe_deletion_target`.
    """
    try:
        entries = list(path.iterdir())
    except OSError:
        return False
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir():
            return False
        if not rmdir_empty_tree(entry):
            return False
    try:
        path.rmdir()
    except OSError:
        return False
    return True


def _newest_dir_mtime(path: Path) -> float:
    """Return the newest mtime of *path* or any directory below it."""
    newest = path.stat().st_mtime
    for dirpath, _dirnames, _filenames in os.walk(path):
        try:
            newest = max(newest, Path(dirpath).stat().st_mtime)
        except OSError:
            continue
    return newest


def prune_empty_dirs_under_roots(
    *, min_age_seconds: float, protected: typing.Collection[Path] = ()
) -> int:
    """Remove old, fileless directory trees directly under torrent roots.

    Protected paths, such as live torrents' save dirs, are never touched. Age
    is the newest directory mtime anywhere in the tree.
    """
    cfg = MiraMediaConfig().misc
    roots = _configured_torrent_roots(cfg)
    forbidden = _application_control_dir_paths(cfg)
    protected_set = {path.resolve() for path in protected}
    cutoff = time.time() - min_age_seconds

    removed = 0
    for root in roots:
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            if child.resolve() in protected_set:
                continue
            if not _is_safe_deletion_target(child, roots, forbidden=forbidden):
                continue
            try:
                if _newest_dir_mtime(child) > cutoff:
                    # A recent nested directory can belong to an active download.
                    continue
                if rmdir_empty_tree(child):
                    removed += 1
                    log.info("Pruned empty torrent dir %s", child)
            except OSError:
                log.debug("Could not prune torrent dir %s", child, exc_info=True)
    return removed
