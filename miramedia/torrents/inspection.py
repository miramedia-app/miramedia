import logging
import re
import typing
from pathlib import Path
from xml.etree.ElementTree import ParseError

import libtorrent

from miramedia import xml_safety
from miramedia.config import MiraMediaConfig
from miramedia.indexers.release_identity import public_btih
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.fetch import _guarded_fetch_torrent, _redact_torrent_url

log = logging.getLogger(__name__)


def _parse_torrent_bytes(
    content: bytes,
) -> "tuple[str, str, list[tuple[str, int]]] | None":
    """Parse a bencoded .torrent payload using libtorrent.

    Returns ``(info_hash_hex, name, files)`` where *info_hash_hex* is a
    lowercase 40-char hex string, *name* is the torrent name, and *files* is
    a list of ``(relative_path_str, size_bytes)`` tuples with the torrent-name
    prefix stripped from multi-file paths — matching the shape previously
    produced by hand-walking the bencoded info dict.

    Returns ``None`` on any parse failure.
    """
    try:
        ti = libtorrent.torrent_info(libtorrent.bdecode(content))
    except Exception:  # noqa: BLE001
        return None

    ih = ti.info_hashes()
    info_hash_hex = str(ih.v1).lower()
    name = ti.name()

    fs = ti.layout()
    files: list[tuple[str, int]] = []
    prefix = name + "/"
    for i in range(fs.num_files()):
        fp = fs.file_path(i)
        # libtorrent prepends the torrent name for multi-file torrents;
        # strip it so the path is relative to the torrent root directory.
        fp = fp.removeprefix(prefix)
        files.append((fp, fs.file_size(i)))

    return info_hash_hex, name, files


class TorrentFile(typing.NamedTuple):
    """A single file inside a torrent payload.

    ``size`` is bytes when known, ``0`` when the backend / payload didn't
    expose a size (treat as "size unknown" in heuristics).
    """

    path: Path
    size: int


class TorrentInspection(typing.NamedTuple):
    """Pre-add view of a torrent.

    ``info_hash`` is the canonical 40-char lower-case hex hash when known.
    ``files`` is the file list pulled from the ``.torrent`` payload, or
    ``None`` for pure magnet links whose file dictionary lives in swarm
    metadata.
    """

    info_hash: str | None
    files: list[TorrentFile] | None


class TorrentSource(typing.NamedTuple):
    """What a client needs to add a torrent.

    ``content`` holds the checked bytes of the ``.torrent`` file. A client gets
    these bytes and never the URL, because a second download can reach another
    address than the checked one. ``magnet`` is set when there is no file.
    """

    info_hash: str
    content: bytes | None = None
    magnet: str | None = None


def _source_from_magnet(magnet: str) -> TorrentSource:
    info_hash = public_btih(magnet)
    if info_hash is None:
        msg = "This magnet does not identify a single valid v1 torrent."
        raise ValueError(msg)
    return TorrentSource(info_hash=info_hash, magnet=magnet)


def load_torrent(indexer_result: IndexerQueryResult) -> TorrentSource:
    """Read the torrent of a search result once, with the address checks."""
    if indexer_result._inspected_torrent is not None:
        return indexer_result._inspected_torrent
    url = indexer_result.download_url
    if url.startswith("magnet:"):
        log.debug("Magnet URL: %s", _redact_torrent_url(url))
        return _source_from_magnet(url)
    try:
        content = _guarded_fetch_torrent(
            url, timeout=MiraMediaConfig().indexers.timeout_seconds
        )
    except Exception as exc:
        log.error(  # noqa: TRY400 — exception text embeds credential URL
            "Failed to download torrent file from %s (%s)",
            _redact_torrent_url(url),
            type(exc).__name__,
        )
        raise
    if isinstance(content, str):
        return _source_from_magnet(content)
    parsed = _parse_torrent_bytes(content)
    if parsed is None:
        msg = "Failed to decode torrent file"
        raise RuntimeError(msg)
    return TorrentSource(info_hash=parsed[0], content=content)


def inspect_torrent(indexer_result: IndexerQueryResult) -> TorrentInspection:
    """Return what we can know about a torrent without joining its swarm.

    * Magnet link → the info-hash. ``files`` is ``None`` (swarm metadata required).
    * ``.torrent`` URL → the info-hash and the file list.
    * Anything we can't reach → both fields ``None``.

    Callers use the hash to consult the deny-list before adding and the file
    list to reject zero-video releases.
    """
    try:
        source = load_torrent(indexer_result)
    except Exception as exc:  # noqa: BLE001
        log.debug(
            "Could not inspect the torrent of %s (%s)",
            indexer_result.title,
            type(exc).__name__,
        )
        return TorrentInspection(info_hash=None, files=None)
    indexer_result._inspected_torrent = source
    parsed = _parse_torrent_bytes(source.content) if source.content else None
    files = (
        [TorrentFile(path=Path(fp), size=size) for fp, size in parsed[2] if fp]
        if parsed
        else None
    )
    return TorrentInspection(info_hash=source.info_hash, files=files or None)


# Heuristic threshold for "this is actually a movie/episode, not a decoy".
# Plenty of bad releases ship a tiny dummy .mkv alongside the real .exe
# payload to defeat naive "any video?" checks. 50 MB filters those decoys
# while still admitting low-bitrate or short-form legit releases.
MIN_MEANINGFUL_VIDEO_BYTES = 50 * 1024 * 1024


def has_meaningful_video(
    files: list["TorrentFile"],
    *,
    min_video_bytes: int = MIN_MEANINGFUL_VIDEO_BYTES,
) -> bool:
    """Return True if the file list looks like a real video release.

    Ignore README clips packaged with a large executable. Other videos that
    meet ``min_video_bytes`` pass regardless of name. Below that threshold,
    filter sample/extras/trailer files and accept a video
    only when no file has a known size. A torrent with only tiny decoy videos
    alongside an ``.exe`` fails this check.
    """
    from miramedia.torrents.parsing import is_sample_or_extra, is_video_file

    videos = [f for f in files if is_video_file(f.path)]
    # A fake episode can pair a movie-sized executable with a README clip
    # well above the size floor. Keep any independently named video eligible.
    if any(f.size >= min_video_bytes for f in suspicious_payload_files(files)):
        videos = [f for f in videos if f.path.stem.casefold() != "readme"]
    # The name filter also matches normal titles and release folders. It must
    # not reject a full-size video: a False result can delete the download.
    if any(f.size >= min_video_bytes for f in videos):
        return True
    real_videos = [f for f in videos if not is_sample_or_extra(f.path)]
    if not real_videos:
        return False
    # No video met the floor. A client that reports sizes reports them for every
    # file, so a zero is only unknown when the whole list is zero.
    return not any(f.size > 0 for f in files)


# File suffixes are unambiguous, unlike executable tokens in release titles.
SUSPICIOUS_FILE_SUFFIXES = frozenset(
    {
        ".exe",
        ".msi",
        ".lnk",
        ".pif",
        ".scr",
        ".bat",
        ".cmd",
        ".com",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".ps1",
        ".jar",
        ".apk",
    }
)


def suspicious_payload_files(files: list["TorrentFile"]) -> list["TorrentFile"]:
    """Return files with an executable or script suffix for log-only signals."""
    return [f for f in files if f.path.suffix.lower() in SUSPICIOUS_FILE_SUFFIXES]


def is_disguised_file(path: Path) -> bool:
    """Return True when a program or an archive has the name of a video.

    No video container starts with these bytes. ``MZ`` alone is too short for a
    decision, so the header of the Windows program must also be there.
    """
    with path.open("rb") as handle:
        head = handle.read(64)
        if head.startswith((b"\x7fELF", b"PK\x03\x04", b"Rar!\x1a\x07", b"7z\xbc\xaf")):
            return True
        if not head.startswith(b"MZ") or len(head) < 64:
            return False
        handle.seek(int.from_bytes(head[60:64], "little"))
        return handle.read(4) == b"PE\0\0"


def unneeded_files(files: list["TorrentFile"]) -> list["TorrentFile"]:
    """Return the files that an import never uses.

    Videos, subtitles and archives stay. A sample or an extra goes only below the
    size of a real video, because the name filter also matches normal titles. The
    result is empty when no video or archive would stay.
    """
    from miramedia.torrents.parsing import (
        is_archive_file,
        is_sample_or_extra,
        is_subtitle_file,
        is_video_file,
    )

    def is_payload(file: TorrentFile) -> bool:
        if is_video_file(file.path):
            return file.size >= MIN_MEANINGFUL_VIDEO_BYTES or not is_sample_or_extra(
                file.path
            )
        return is_archive_file(file.path)

    if not any(is_payload(f) for f in files):
        return []
    return [f for f in files if not is_payload(f) and not is_subtitle_file(f.path)]


def parse_nzb_file(content: bytes, filename: str) -> tuple[str, int]:
    """Return the release name and the size of an .nzb file.

    The file name is the release name, as in SABnzbd. Raises ``ValueError`` when
    the content is no NZB document with at least one segment.
    """
    try:
        root = xml_safety.fromstring(content)
    except ParseError as exc:
        msg = "Failed to decode the .nzb file"
        raise ValueError(msg) from exc
    if root.tag.rpartition("}")[2] != "nzb":
        msg = "The file is no NZB document"
        raise ValueError(msg)
    sizes = [int(s.get("bytes") or 0) for s in root.iterfind(".//{*}segment")]
    name = re.sub(r"\.nzb$", "", filename.strip(), flags=re.IGNORECASE)
    if not sizes or min(sizes) < 0 or not name:
        msg = "The .nzb file has no segments or no name"
        raise ValueError(msg)
    return name, sum(sizes)


def parse_magnet_or_torrent_file(
    magnet_link: str | None = None,
    torrent_file_content: bytes | None = None,
) -> tuple[str, str, str]:
    """
    Parse a magnet link or .torrent file to extract the torrent name, hash,
    and a magnet URI usable by any download client.

    Returns: (name, info_hash, magnet_uri)
    """
    if magnet_link:
        info_hash = _source_from_magnet(magnet_link).info_hash
        params = libtorrent.parse_magnet_uri(magnet_link)
        name = params.name or "Unknown"
        return name, info_hash, magnet_link

    if torrent_file_content is None:
        msg = "Either magnet_link or torrent_file_content must be provided"
        raise ValueError(msg)

    try:
        ti = libtorrent.torrent_info(libtorrent.bdecode(torrent_file_content))
    except Exception as exc:
        msg = "Failed to decode torrent file"
        raise ValueError(msg) from exc

    ih = ti.info_hashes()
    info_hash = str(ih.v1).lower()
    name = ti.name()

    # Build a magnet URI from the .torrent file so all download clients work
    magnet_uri = libtorrent.make_magnet_uri(ti)

    return name, info_hash, magnet_uri
