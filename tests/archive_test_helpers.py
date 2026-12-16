"""Shared helpers for archive extraction tests."""

from __future__ import annotations

import tarfile
from pathlib import Path

from miramedia.imports.archive_publication import (
    ARCHIVE_CONTAINER_PREFIX,
    PAYLOAD_DIR_NAME,
    is_complete_archive_container,
)


def payload_root(destination: Path) -> Path:
    containers = sorted(destination.glob(f"{ARCHIVE_CONTAINER_PREFIX}*"))
    assert len(containers) == 1
    return containers[0] / PAYLOAD_DIR_NAME


def payload_file(destination: Path, *parts: str) -> Path:
    for container in container_paths(destination):
        candidate = container / PAYLOAD_DIR_NAME / Path(*parts)
        if candidate.exists():
            return candidate
    msg = f"payload file not found under {destination}: {'/'.join(parts)}"
    raise AssertionError(msg)


def build_ustar_member_bytes(
    name: str,
    data: bytes = b"",
    *,
    is_dir: bool = False,
) -> bytes:
    if is_dir:
        if not name.endswith("/"):
            name = f"{name}/"
        data = b""
    header = bytearray(512)
    name_b = name.encode("ascii")
    header[0 : len(name_b)] = name_b
    header[124:136] = f"{len(data):o}".encode().rjust(11, b"0") + b"\0"
    header[156:157] = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
    chksum, _ = tarfile.calc_chksums(header)
    header[148:156] = f"{chksum:06o}\0 ".encode("ascii")
    padding = (512 - (len(data) % 512)) % 512
    return bytes(header) + data + b"\0" * padding


def build_ustar_archive_bytes(
    *entries: tuple[str, bytes] | tuple[str, bytes, bool],
) -> bytes:
    blocks: list[bytes] = []
    for entry in entries:
        if len(entry) == 2:
            name, data = entry
            is_dir = False
        else:
            name, data, is_dir = entry
        blocks.append(build_ustar_member_bytes(name, data, is_dir=is_dir))
    return b"".join(blocks) + b"\0" * 512


def container_paths(destination: Path) -> list[Path]:
    return sorted(
        path
        for path in destination.glob(f"{ARCHIVE_CONTAINER_PREFIX}*")
        if path.is_dir() and is_complete_archive_container(path)
    )
