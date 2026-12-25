import asyncio
import contextlib
import json
import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import anyio
import anyio.lowlevel
import pytest

from miramedia.encode.commit import (
    EncodeRecoveryError,
    UncertainPublicationCommitError,
    _rollback_db,
    apply_on_disk,
    commit_encoded_file,
    copying_backup_path,
    finalize_published_file,
    naming_tuple_taken,
    recover_interrupted_publish,
    rollback_published_file,
)
from miramedia.torrents.mediainfo import MediaFileInfo

_SYNTHETIC_ACK_LOSS = ConnectionError("synthetic publication acknowledgement loss")


def test_same_path_replaces_video_and_keeps_sidecar(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "Film.work.mkv"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"old")
    working.write_bytes(b"new")
    sidecar.write_text("subtitle")
    result = apply_on_disk(source=source, working=working, dest=source, job_id=uuid4())
    assert result.read_bytes() == b"new"
    assert sidecar.read_text() == "subtitle"


def test_two_videos_with_one_stem_both_keep_the_subtitle(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    other = tmp_path / "Film.avi"
    working = tmp_path / "Film.work.mp4"
    dest = tmp_path / "Film.h264.mp4"
    for path in (source, other, working):
        path.write_bytes(path.name.encode())
    (tmp_path / "Film.en.srt").write_text("subtitle")
    job_id = uuid4()

    apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
    finalize_published_file(source=source, job_id=job_id, expected_dest=dest)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "Film.avi",
        "Film.en.srt",
        "Film.h264.en.srt",
        "Film.h264.mp4",
    ]


def test_renames_sidecar_and_keeps_original_on_collision(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "Film.work.mp4"
    dest = tmp_path / "Film.h264.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    (tmp_path / "Film.h264.en.srt").write_text("existing")
    with pytest.raises(FileExistsError):
        apply_on_disk(source=source, working=working, dest=dest, job_id=uuid4())
    assert source.read_bytes() == b"original"
    assert working.read_bytes() == b"encoded"
    assert sidecar.read_text() == "subtitle"


def test_extension_and_stem_change_commits_with_sidecar(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "Film.work.mp4"
    dest = tmp_path / "Film.h264.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"source")
    working.write_bytes(b"encoded")
    sidecar.write_text("sub")
    assert (
        apply_on_disk(source=source, working=working, dest=dest, job_id=uuid4()) == dest
    )
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"source"
    source.with_name(f".{source.name}.encode-{uuid4().hex}.backup")
    assert (tmp_path / "Film.h264.en.srt").read_text() == "sub"


def test_other_videos_are_never_published_as_sidecars(tmp_path: Path) -> None:
    source = tmp_path / "Old.mkv"
    working = tmp_path / "Old.work.mp4"
    dest = tmp_path / "New.mp4"
    other = tmp_path / "Old.mp4"
    extended = tmp_path / "Old.Extended.mkv"
    extended_subtitle = tmp_path / "Old.Extended.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    other.write_bytes(b"other video")
    extended.write_bytes(b"extended video")
    extended_subtitle.write_text("extended subtitle")
    (tmp_path / "Old.en.srt").write_text("subtitle")
    job_id = uuid4()

    apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
    finalize_published_file(source=source, job_id=job_id, expected_dest=dest)

    assert dest.read_bytes() == b"encoded"
    assert other.read_bytes() == b"other video"
    assert extended.read_bytes() == b"extended video"
    assert extended_subtitle.read_text() == "extended subtitle"
    assert (tmp_path / "New.en.srt").read_text() == "subtitle"
    assert not source.exists()


@pytest.mark.parametrize(
    "operation",
    [
        lambda source, job_id: finalize_published_file(
            source=source, job_id=job_id, expected_dest=source.with_name("New.mp4")
        ),
        recover_interrupted_publish,
    ],
    ids=["finalize", "recover"],
)
def test_manifest_with_destination_as_sidecar_target_changes_no_file(
    tmp_path: Path, operation: Callable[..., None]
) -> None:
    source = tmp_path / "Old.mkv"
    dest = tmp_path / "New.mp4"
    job_id = uuid4()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    source.write_bytes(b"original")
    backup.hardlink_to(source)
    dest.write_bytes(b"other video")
    _manifest(source, job_id).write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": [
                    {
                        "original": str(tmp_path / "Old.mp4"),
                        "target": str(dest),
                        "temp": str(tmp_path / f".Old.mp4.encode-{job_id.hex}.tmp"),
                    }
                ],
            }
        )
    )

    with pytest.raises(EncodeRecoveryError):
        operation(source=source, job_id=job_id)

    assert source.read_bytes() == b"original"
    assert backup.read_bytes() == b"original"
    assert dest.read_bytes() == b"other video"


class _SimulatedCrashError(Exception):
    pass


def _crash_after_file_step(monkeypatch: pytest.MonkeyPatch, step: int) -> None:
    """Let ``step`` renames or deletes reach the disk, then stop the process."""
    done = 0

    def crashing(operation):
        def run(*args, **kwargs):
            nonlocal done
            result = operation(*args, **kwargs)
            done += 1
            if done == step:
                raise _SimulatedCrashError
            return result

        return run

    monkeypatch.setattr(Path, "replace", crashing(Path.replace))
    monkeypatch.setattr(Path, "unlink", crashing(Path.unlink))


@pytest.mark.parametrize("dest_name", ["Film.mkv", "Film.h264.mp4"])
@pytest.mark.parametrize("hardlink", [True, False])
@pytest.mark.parametrize("published", [True, False])
@pytest.mark.parametrize("step", range(1, 6))
def test_restore_can_run_again_after_a_crash_at_each_file_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dest_name: str,
    hardlink: bool,
    published: bool,
    step: int,
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    sidecar = tmp_path / "Film.en.srt"
    dest = tmp_path / dest_name
    job_id = uuid4()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    if not hardlink:
        monkeypatch.setattr(
            os, "link", lambda *_a, **_k: (_ for _ in ()).throw(OSError())
        )
    apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
    if not published:
        # The state just before the output takes the library name.
        dest.unlink()
        if not source.exists():
            if hardlink:
                source.hardlink_to(backup)
            else:
                shutil.copy2(backup, source)

    with monkeypatch.context() as crash:
        _crash_after_file_step(crash, step)
        with contextlib.suppress(_SimulatedCrashError):
            recover_interrupted_publish(source=source, job_id=job_id)

    # Startup recovery finds the job only through a file at the source name.
    assert source.is_file()
    recover_interrupted_publish(source=source, job_id=job_id)

    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {
        "Film.mkv": b"original",
        "Film.en.srt": b"subtitle",
    }


def test_failed_publication_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mkv"
    job_id = uuid4()
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    replace = Path.replace

    def refuse_output(self: Path, target: Path) -> Path:
        if self == working:
            raise PermissionError
        return replace(self, target)

    with monkeypatch.context() as failure:
        failure.setattr(Path, "replace", refuse_output)
        with pytest.raises(PermissionError):
            apply_on_disk(source=source, working=working, dest=source, job_id=job_id)
    assert source.read_bytes() == b"original"

    apply_on_disk(source=source, working=working, dest=source, job_id=job_id)
    assert source.read_bytes() == b"encoded"


def test_rejects_paths_outside_same_directory_without_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mkv"
    working = tmp_path / "working.mkv"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    source.write_bytes(b"source")
    working.write_bytes(b"working")
    with pytest.raises(ValueError, match="must share a directory"):
        apply_on_disk(
            source=source,
            working=working,
            dest=elsewhere / "target.mkv",
            job_id=uuid4(),
        )
    assert source.read_bytes() == b"source"
    assert working.read_bytes() == b"working"


def test_changed_source_keeps_replacement_and_verified_output(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    working = tmp_path / "working.mkv"
    source.write_bytes(b"before")
    working.write_bytes(b"verified")
    initial = source.stat()
    source.write_bytes(b"external replacement")
    with pytest.raises(RuntimeError, match="Source changed"):
        apply_on_disk(
            source=source,
            working=working,
            dest=source,
            expected_source_stat=(initial.st_ino, initial.st_mtime_ns, initial.st_size),
            job_id=uuid4(),
        )
    assert source.read_bytes() == b"external replacement"
    assert working.read_bytes() == b"verified"


def test_published_file_can_roll_back_video_and_sidecar(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    dest = tmp_path / "Film.h264.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    job_id = uuid4()
    apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
    rollback_published_file(source=source, dest=dest, job_id=job_id)
    assert source.read_bytes() == b"original"
    assert sidecar.read_text() == "subtitle"
    assert not dest.exists()


@pytest.mark.parametrize("failure", ["inventory", "commit"])
def test_database_failure_restores_original_and_sidecar(
    tmp_path: Path, monkeypatch, failure: str
) -> None:
    from miramedia.encode import commit as commit_module

    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("sub")
    movie_file = SimpleNamespace(
        movie_id=uuid4(),
        quality="720p",
        codec="h264",
        variant="",
        extra="",
        source="",
        hdr=False,
        sha1="old",
        import_error=None,
        id=uuid4(),
    )
    movie = SimpleNamespace()

    class Session:
        async def get(self, model, _id):
            return movie_file if model is commit_module.MovieFile else movie

        async def execute(self, _query):
            return SimpleNamespace(all=list)

        async def flush(self):
            return None

        async def commit(self):
            if failure == "commit":
                msg = "commit rejected"
                raise RuntimeError(msg)

        async def rollback(self):
            return None

    async def upsert(*_args, **_kwargs):
        if failure == "inventory":
            msg = "inventory rejected"
            raise RuntimeError(msg)

    job_id = uuid4()
    monkeypatch.setattr(commit_module, "movie_file_stem", lambda *_args: "Film.h265")
    monkeypatch.setattr(commit_module, "upsert_inventory_path", upsert)
    monkeypatch.setattr(commit_module.repository, "finish", AsyncMock())
    expected_error = (
        UncertainPublicationCommitError if failure == "commit" else RuntimeError
    )
    with pytest.raises(expected_error):
        asyncio.run(
            commit_encoded_file(
                db=Session(),
                kind="movie",
                file_id=movie_file.id,
                source=source,
                working=working,
                output_info=MediaFileInfo(
                    height=1080, video_codec="h265", audio_codec="aac", container="mp4"
                ),
                job_id=job_id,
            )
        )
    if failure == "inventory":
        assert source.read_bytes() == b"original"
        assert sidecar.read_text() == "sub"
        assert not (tmp_path / "Film.h265.mp4").exists()
        assert not list(tmp_path.glob(".miramedia-encode-*.json"))
    else:
        dest = tmp_path / "Film.h265.mp4"
        assert dest.read_bytes() == b"encoded"
        assert source.read_bytes() == b"original"
        assert (tmp_path / "Film.h265.en.srt").read_text() == "sub"
        assert _manifest(source, job_id).is_file()


@pytest.mark.parametrize("boundary", ["prepared", "published", "committed"])
def test_publish_crash_boundaries_are_recoverable(
    tmp_path: Path, boundary: str
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    dest = tmp_path / "Film.h264.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    if boundary == "prepared":
        import json

        backup.hardlink_to(source)
        (tmp_path / f".miramedia-encode-{job_id.hex}.json").write_text(
            json.dumps(
                {
                    "job_id": str(job_id),
                    "source": str(source),
                    "dest": str(dest),
                    "backup": str(backup),
                    "sidecars": [],
                }
            )
        )
    else:
        apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
        assert source.read_bytes() == b"original"
        assert backup.stat().st_ino == source.stat().st_ino
        if boundary == "committed":
            finalize_published_file(source=source, job_id=job_id, expected_dest=dest)
        else:
            recover_interrupted_publish(source=source, job_id=job_id)
    if boundary == "committed":
        assert dest.read_bytes() == b"encoded"
        assert not source.exists()
    else:
        assert source.read_bytes() == b"original"
        assert not dest.exists()


def test_naming_collision_ignores_self() -> None:
    assert (
        naming_tuple_taken(("self", 1, "h264", "", ""), (1, "h264", "", ""), "self")
        is False
    )
    assert (
        naming_tuple_taken(("other", 1, "h264", "", ""), (1, "h264", "", ""), "self")
        is True
    )


def test_source_fingerprint_rejects_replacement(tmp_path: Path) -> None:
    from miramedia.encode.commit import (
        SourceChangedError,
        require_source_fingerprint,
        source_fingerprint,
    )

    source = tmp_path / "source.mkv"
    replacement = tmp_path / "replacement.mkv"
    source.write_bytes(b"source")
    replacement.write_bytes(b"other")
    original_fingerprint = source_fingerprint(source)
    replacement.replace(source)
    with pytest.raises(SourceChangedError):
        require_source_fingerprint(source, original_fingerprint)


def test_malicious_manifest_does_not_delete_source_or_unrelated_destination(
    tmp_path: Path,
) -> None:
    import json

    source = tmp_path / "Film.mkv"
    victim = tmp_path / "unrelated.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    victim.write_bytes(b"do not delete")
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(victim),
                "backup": str(backup),
                "sidecars": [],
            }
        )
    )

    with pytest.raises(ValueError, match="destination"):
        finalize_published_file(
            source=source,
            job_id=job_id,
            expected_dest=source.with_name("Film.safe.mp4"),
        )

    assert source.read_bytes() == b"original"
    assert victim.read_bytes() == b"do not delete"
    assert manifest.exists()


def test_recovery_restores_only_recorded_sidecars_in_partial_staging_crash(
    tmp_path: Path,
) -> None:
    import json

    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    working = tmp_path / "working.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    dest.write_bytes(b"encoded")
    working.write_bytes(b"unused")
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    backup.hardlink_to(source)
    staged = tmp_path / f".Film.en.srt.encode-{job_id.hex}.tmp"
    staged.write_text("english")
    target_es = tmp_path / "Film.h264.es.srt"
    target_es.write_text("spanish")
    unrelated = tmp_path / "Film.h264.unrelated.srt"
    unrelated.write_text("unrelated")
    (tmp_path / f".miramedia-encode-{job_id.hex}.json").write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": [
                    {
                        "original": str(tmp_path / "Film.en.srt"),
                        "target": str(tmp_path / "Film.h264.en.srt"),
                        "temp": str(staged),
                    },
                    {
                        "original": str(tmp_path / "Film.es.srt"),
                        "target": str(target_es),
                        "temp": str(tmp_path / f".Film.es.srt.encode-{job_id.hex}.tmp"),
                    },
                ],
            }
        )
    )

    recover_interrupted_publish(source=source, job_id=job_id)

    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.en.srt").read_text() == "english"
    assert (tmp_path / "Film.es.srt").read_text() == "spanish"
    assert not staged.exists()
    assert not dest.exists()
    assert unrelated.read_text() == "unrelated"


def test_partial_copying_backup_removed_when_copy_fails(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    dest = tmp_path / "Film.h264.mp4"
    sidecar = tmp_path / "Film.en.srt"
    job_id = uuid4()
    source.write_bytes(b"original-video")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    copying = copying_backup_path(source, job_id)

    def fail_after_partial(_src: Path, dst: Path, **_kwargs: object) -> None:
        dst.write_bytes(b"partial")
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(os, "link", lambda *_a, **_k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(shutil, "copy2", fail_after_partial)

    with pytest.raises(OSError, match="disk full"):
        apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)

    assert source.read_bytes() == b"original-video"
    assert sidecar.read_text() == "subtitle"
    assert not copying.exists()
    assert not dest.exists()


def test_link_fallback_copy_publishes_when_hardlink_unavailable(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    dest = tmp_path / "Film.h264.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    monkeypatch.setattr(os, "link", lambda *_a, **_k: (_ for _ in ()).throw(OSError()))

    assert (
        apply_on_disk(source=source, working=working, dest=dest, job_id=job_id) == dest
    )
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.exists()
    assert not copying_backup_path(source, job_id).exists()


def test_recover_cleans_interrupted_copying_twice(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    copying = copying_backup_path(source, job_id)
    copying.write_bytes(b"partial-backup")
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": [],
            }
        )
    )

    recover_interrupted_publish(source=source, job_id=job_id)
    recover_interrupted_publish(source=source, job_id=job_id)

    assert source.read_bytes() == b"original"
    assert not copying.exists()
    assert not manifest.exists()
    assert not dest.exists()


def test_copying_cleanup_failure_keeps_manifest(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    job_id = uuid4()
    source.write_bytes(b"original")
    copying = copying_backup_path(source, job_id)
    copying.write_bytes(b"partial")
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(
                    source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
                ),
                "sidecars": [],
            }
        )
    )
    original_unlink = Path.unlink

    def unlink_copying_only(self: Path, missing_ok: bool = False) -> None:
        if self == copying:
            msg = "permission denied"
            raise OSError(msg)
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_copying_only)

    recover_interrupted_publish(source=source, job_id=job_id)

    assert copying.exists()
    assert manifest.exists()
    assert source.read_bytes() == b"original"


def test_unrelated_copying_filename_is_not_removed(tmp_path: Path) -> None:
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    other_job = uuid4()
    job_id = uuid4()
    source.write_bytes(b"original")
    unrelated = copying_backup_path(source, other_job)
    unrelated.write_bytes(b"someone-elses-partial")
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(
                    source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
                ),
                "sidecars": [],
            }
        )
    )

    recover_interrupted_publish(source=source, job_id=job_id)

    assert unrelated.exists()
    assert unrelated.read_bytes() == b"someone-elses-partial"
    assert not manifest.exists()


def test_copying_symlink_fails_closed_without_touching_target(
    tmp_path: Path,
) -> None:
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    victim = tmp_path / "victim.bin"
    job_id = uuid4()
    source.write_bytes(b"original")
    victim.write_bytes(b"protected")
    copying = copying_backup_path(source, job_id)
    copying.symlink_to(victim)
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(
                    source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
                ),
                "sidecars": [],
            }
        )
    )

    recover_interrupted_publish(source=source, job_id=job_id)

    assert victim.read_bytes() == b"protected"
    assert copying.is_symlink()
    assert manifest.exists()
    assert source.read_bytes() == b"original"


def test_publication_liveness(tmp_path: Path, monkeypatch) -> None:
    """A sibling task must run while publication is paused on disk."""
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    entered = threading.Event()
    sibling_ran = threading.Event()
    real_apply = commit_module.apply_on_disk
    job_id = uuid4()

    def blocked_apply(**kwargs):
        assert kwargs.get("job_id") == job_id
        for value in kwargs.values():
            assert value is not session
            assert value is not movie_file
        entered.set()
        if not sibling_ran.wait(timeout=2):
            msg = "publication blocked the event loop"
            raise AssertionError(msg)
        return real_apply(**kwargs)

    monkeypatch.setattr(commit_module, "apply_on_disk", blocked_apply)

    async def sibling() -> None:
        saw_entry = await asyncio.to_thread(entered.wait, 2)
        if not saw_entry:
            msg = "publication did not start"
            raise AssertionError(msg)
        sibling_ran.set()

    async def main() -> None:
        sibling_task = asyncio.create_task(sibling())
        try:
            await _commit_movie(
                source, working, movie_file, session=session, job_id=job_id
            )
        finally:
            entered.set()
            sibling_ran.set()
            await asyncio.wait_for(sibling_task, timeout=3)

    asyncio.run(main())
    dest = tmp_path / "Film.h265.mp4"
    assert dest.read_bytes() == b"encoded"
    assert not sidecar.exists()
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert source.read_bytes() == b"original"
    assert not copying_backup_path(source, job_id).exists()
    manifest = _manifest(source, job_id)
    assert manifest.is_file()
    assert json.loads(manifest.read_text())["job_id"] == str(job_id)
    assert finish.await_args.kwargs["status"] == "completed"


def test_copy_fallback_publishes_without_a_hardlink(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    _commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    job_id = uuid4()
    monkeypatch.setattr(os, "link", lambda *_a, **_k: (_ for _ in ()).throw(OSError()))

    dest = asyncio.run(
        _commit_movie(source, working, movie_file, session=session, job_id=job_id)
    )

    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert not sidecar.exists()
    assert not copying_backup_path(source, job_id).exists()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.is_file()
    assert _manifest(source, job_id).is_file()
    assert finish.await_args.kwargs["status"] == "completed"


def test_publication_failure_leaves_source_and_sidecar(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    _commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    dest = tmp_path / "Film.h265.mp4"
    dest.write_bytes(b"blocker")

    with pytest.raises(FileExistsError):
        asyncio.run(_commit_movie(source, working, movie_file, session=session))

    assert source.read_bytes() == b"original"
    assert sidecar.read_text() == "subtitle"
    assert dest.read_bytes() == b"blocker"
    assert not list(tmp_path.glob(".miramedia-encode-*.json"))
    assert finish.await_count == 0


def test_cancel_during_copy_restores_files(tmp_path: Path, monkeypatch) -> None:
    _assert_cancel_during_copy(tmp_path, monkeypatch, repeats=1)


def test_repeated_cancel_during_copy_restores_once(tmp_path: Path, monkeypatch) -> None:
    _assert_cancel_during_copy(tmp_path, monkeypatch, repeats=2)


def test_changed_identity_restores_published_files(tmp_path: Path, monkeypatch) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    job_id = uuid4()
    real_apply = commit_module.apply_on_disk

    def apply_and_change(**kwargs):
        result = real_apply(**kwargs)
        movie_file.variant = "director"
        return result

    monkeypatch.setattr(commit_module, "apply_on_disk", apply_and_change)

    with pytest.raises(ValueError, match="identity changed"):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    assert source.read_bytes() == b"original"
    assert sidecar.read_text() == "subtitle"
    assert not (tmp_path / "Film.h265.mp4").exists()
    assert not _manifest(source, job_id).exists()
    assert finish.await_count == 0


def test_validation_failure_keeps_target_when_copying_cleanup_fails(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    source = source.resolve()
    working = working.resolve()
    commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    job_id = uuid4()
    copying = copying_backup_path(source, job_id)
    real_apply = commit_module.apply_on_disk
    original_unlink = Path.unlink

    def apply_and_leave_copying(**kwargs):
        result = real_apply(**kwargs)
        copying.write_bytes(b"partial")
        movie_file.variant = "director"
        return result

    def unlink_copying_only(self: Path, missing_ok: bool = False) -> None:
        if self == copying:
            msg = "permission denied"
            raise OSError(msg)
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(commit_module, "apply_on_disk", apply_and_leave_copying)
    monkeypatch.setattr(Path, "unlink", unlink_copying_only)

    with pytest.raises(ValueError, match="identity changed"):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    dest = tmp_path / "Film.h265.mp4"
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert not sidecar.exists()
    assert copying.is_file()
    assert _manifest(source, job_id).is_file()
    assert finish.await_count == 0


def test_cancelled_commit_keeps_output_and_manifest(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, _sidecar, movie_file = _movie_paths(tmp_path)
    started = asyncio.Event()

    async def block_commit() -> None:
        started.set()
        await asyncio.Event().wait()

    commit_module, session, finish = _install_movie(
        monkeypatch, movie_file, on_commit=block_commit
    )
    job_id = uuid4()

    def reject_rollback(*_args, **_kwargs):
        msg = "rollback ran after an uncertain commit"
        raise AssertionError(msg)

    monkeypatch.setattr(commit_module, "rollback_published_file", reject_rollback)

    async def main() -> None:
        task = asyncio.create_task(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )
        try:
            assert await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(task, timeout=5)

    asyncio.run(main())
    dest = tmp_path / "Film.h265.mp4"
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert _manifest(source, job_id).is_file()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.is_file()
    assert finish.await_args.kwargs["status"] == "completed"


def test_commit_error_after_durable_commit_preserves_recoverable_files(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    job_id = uuid4()
    durable = {"committed": False, "inventory": None}

    async def mark_durable() -> None:
        durable["committed"] = True

    commit_module, session, finish = _install_movie(
        monkeypatch,
        movie_file,
        on_commit=mark_durable,
        commit_error=_SYNTHETIC_ACK_LOSS,
        durable=durable,
    )
    rollbacks: list[str] = []

    def reject_rollback(**_kwargs) -> None:
        rollbacks.append("called")
        msg = "filesystem rollback ran after uncertain commit"
        raise AssertionError(msg)

    monkeypatch.setattr(commit_module, "rollback_published_file", reject_rollback)

    with pytest.raises(UncertainPublicationCommitError):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    dest = tmp_path / "Film.h265.mp4"
    assert durable["committed"]
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert not sidecar.exists()
    assert _manifest(source, job_id).is_file()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.read_bytes() == b"original"
    assert finish.await_args.kwargs["status"] == "completed"
    assert rollbacks == []


def test_keyboard_interrupt_during_durable_commit_propagates_and_preserves_files(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    job_id = uuid4()
    durable = {"committed": False}

    async def mark_durable() -> None:
        durable["committed"] = True

    commit_module, session, finish = _install_movie(
        monkeypatch,
        movie_file,
        on_commit=mark_durable,
        commit_error=KeyboardInterrupt(),
        durable=durable,
    )
    rollbacks: list[str] = []

    def reject_rollback(**_kwargs) -> None:
        rollbacks.append("called")
        msg = "filesystem rollback ran after commit-phase interrupt"
        raise AssertionError(msg)

    monkeypatch.setattr(commit_module, "rollback_published_file", reject_rollback)

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    dest = tmp_path / "Film.h265.mp4"
    assert durable["committed"]
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert not sidecar.exists()
    assert _manifest(source, job_id).is_file()
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.read_bytes() == b"original"
    assert finish.await_args.kwargs["status"] == "completed"
    assert rollbacks == []


def test_commit_error_without_durable_commit_preserves_recoverable_files(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, _sidecar, movie_file = _movie_paths(tmp_path)
    job_id = uuid4()
    durable = {"committed": False}

    commit_module, session, finish = _install_movie(
        monkeypatch,
        movie_file,
        commit_error=_SYNTHETIC_ACK_LOSS,
        durable=durable,
    )
    rollbacks: list[str] = []

    def reject_rollback(**_kwargs) -> None:
        rollbacks.append("called")
        msg = "filesystem rollback ran after uncertain commit"
        raise AssertionError(msg)

    monkeypatch.setattr(commit_module, "rollback_published_file", reject_rollback)

    with pytest.raises(UncertainPublicationCommitError):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    dest = tmp_path / "Film.h265.mp4"
    assert not durable["committed"]
    dest = tmp_path / "Film.h265.mp4"
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert _manifest(source, job_id).is_file()
    assert backup.read_bytes() == b"original"
    assert finish.await_args.kwargs["status"] == "completed"
    assert rollbacks == []


def test_same_path_commit_error_preserves_backup_as_original(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    movie_file = SimpleNamespace(
        movie_id=uuid4(),
        quality="720p",
        codec="h264",
        variant="",
        extra="",
        source="",
        hdr=False,
        sha1="old",
        import_error=None,
        id=uuid4(),
    )
    job_id = uuid4()
    _commit_module, session, finish = _install_movie(
        monkeypatch,
        movie_file,
        commit_error=_SYNTHETIC_ACK_LOSS,
        stem="Film",
    )

    with pytest.raises(UncertainPublicationCommitError):
        asyncio.run(
            commit_encoded_file(
                db=session,
                kind="movie",
                file_id=movie_file.id,
                source=source,
                working=working,
                output_info=MediaFileInfo(
                    height=1080,
                    video_codec="h265",
                    audio_codec="aac",
                    container="mkv",
                ),
                job_id=job_id,
            )
        )

    assert source.read_bytes() == b"encoded"
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    assert backup.read_bytes() == b"original"
    assert sidecar.read_text() == "subtitle"
    assert _manifest(source, job_id).is_file()
    assert finish.await_args.kwargs["status"] == "completed"


def test_changed_path_commit_error_preserves_sidecars_and_dest(
    tmp_path: Path, monkeypatch
) -> None:
    source, working, _sidecar, movie_file = _movie_paths(tmp_path)
    job_id = uuid4()
    _commit_module, session, finish = _install_movie(
        monkeypatch,
        movie_file,
        commit_error=_SYNTHETIC_ACK_LOSS,
    )

    with pytest.raises(UncertainPublicationCommitError):
        asyncio.run(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )

    dest = tmp_path / "Film.h265.mp4"
    assert dest.read_bytes() == b"encoded"
    assert source.read_bytes() == b"original"
    assert (tmp_path / "Film.h265.en.srt").read_text() == "subtitle"
    assert not _sidecar.exists()
    assert _manifest(source, job_id).is_file()
    assert finish.await_args.kwargs["status"] == "completed"


def test_pre_commit_inventory_error_restores_source(
    tmp_path: Path, monkeypatch
) -> None:
    test_database_failure_restores_original_and_sidecar(
        tmp_path, monkeypatch, "inventory"
    )


def _assert_cancel_during_copy(tmp_path: Path, monkeypatch, *, repeats: int) -> None:
    source, working, sidecar, movie_file = _movie_paths(tmp_path)
    commit_module, session, finish = _install_movie(monkeypatch, movie_file)
    job_id = uuid4()
    entered = threading.Event()
    release = threading.Event()
    state = {"publishing": False, "rollbacks": 0, "overlap": False}
    real_apply = commit_module.apply_on_disk
    real_rollback = commit_module.rollback_published_file

    def blocked_apply(**kwargs):
        state["publishing"] = True
        try:
            entered.set()
            if not release.wait(timeout=5):
                msg = "publication barrier timed out"
                raise TimeoutError(msg)
            if state["rollbacks"]:
                state["overlap"] = True
            return real_apply(**kwargs)
        finally:
            state["publishing"] = False

    def guarded_rollback(**kwargs):
        if state["publishing"]:
            state["overlap"] = True
        state["rollbacks"] += 1
        return real_rollback(**kwargs)

    monkeypatch.setattr(commit_module, "apply_on_disk", blocked_apply)
    monkeypatch.setattr(commit_module, "rollback_published_file", guarded_rollback)

    async def main() -> None:
        task = asyncio.create_task(
            _commit_movie(source, working, movie_file, session=session, job_id=job_id)
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            for _repeat in range(repeats):
                task.cancel()
                await asyncio.sleep(0)
            assert state["rollbacks"] == 0
            assert state["publishing"] is True
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(task, timeout=5)

    asyncio.run(main())
    assert not state["overlap"]
    assert state["rollbacks"] == 1
    assert source.read_bytes() == b"original"
    assert sidecar.read_text() == "subtitle"
    assert not (tmp_path / "Film.h265.mp4").exists()
    assert not _manifest(source, job_id).exists()
    assert not copying_backup_path(source, job_id).exists()
    assert finish.await_count == 0


def _movie_paths(tmp_path: Path):
    source = tmp_path / "Film.mkv"
    working = tmp_path / "working.mp4"
    sidecar = tmp_path / "Film.en.srt"
    source.write_bytes(b"original")
    working.write_bytes(b"encoded")
    sidecar.write_text("subtitle")
    movie_file = SimpleNamespace(
        movie_id=uuid4(),
        quality="720p",
        codec="h264",
        variant="",
        extra="",
        source="",
        hdr=False,
        sha1="old",
        import_error=None,
        id=uuid4(),
    )
    return source, working, sidecar, movie_file


def _install_movie(monkeypatch, movie_file, **session_kwargs):
    from miramedia.encode import commit as commit_module

    stem = session_kwargs.pop("stem", "Film.h265")
    session = _MovieSession(movie_file, **session_kwargs)
    finish = AsyncMock()
    monkeypatch.setattr(commit_module, "movie_file_stem", lambda *_args: stem)
    monkeypatch.setattr(commit_module, "upsert_inventory_path", AsyncMock())
    monkeypatch.setattr(commit_module.repository, "finish", finish)
    return commit_module, session, finish


class _MovieSession:
    def __init__(
        self,
        movie_file,
        *,
        peers=None,
        on_commit=None,
        commit_error=None,
        durable=None,
    ):
        self.movie_file = movie_file
        self.movie = SimpleNamespace()
        self.peers = [] if peers is None else peers
        self.on_commit = on_commit
        self.commit_error = commit_error
        self.durable = durable if durable is not None else {"committed": False}
        self.loop_thread = None

    def _check_thread(self) -> None:
        current = threading.current_thread()
        if self.loop_thread is None:
            self.loop_thread = current
            return
        if current is not self.loop_thread:
            msg = "database session entered a filesystem thread"
            raise AssertionError(msg)

    async def get(self, model, _id):
        from miramedia.encode import commit as commit_module

        self._check_thread()
        if model is commit_module.MovieFile:
            return self.movie_file
        return self.movie

    async def execute(self, _query):
        self._check_thread()
        peers = list(self.peers)
        return SimpleNamespace(all=lambda: peers)

    async def flush(self):
        self._check_thread()

    async def commit(self):
        self._check_thread()
        if self.on_commit is not None:
            await self.on_commit()
        if self.commit_error is not None:
            raise self.commit_error
        self.durable["committed"] = True

    async def rollback(self):
        self._check_thread()
        self.durable["rolled_back"] = True


def _commit_movie(source, working, movie_file, *, session, job_id=None):
    return commit_encoded_file(
        db=session,
        kind="movie",
        file_id=movie_file.id,
        source=source,
        working=working,
        output_info=MediaFileInfo(
            height=1080, video_codec="h265", audio_codec="aac", container="mp4"
        ),
        job_id=job_id or uuid4(),
    )


def _manifest(source: Path, job_id) -> Path:
    return source.with_name(f".miramedia-encode-{job_id.hex}.json")


def test_cancellation_during_the_cleanup_of_a_failed_publication_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, working, _sidecar, movie_file = _movie_paths(tmp_path)
    commit_module, session, _finish = _install_movie(monkeypatch, movie_file)
    failure = ValueError("the row changed")
    monkeypatch.setattr(
        commit_module, "_persist_publication", AsyncMock(side_effect=failure)
    )
    real_restore = commit_module._restore_after_failed_publish
    caller: list[asyncio.Task[Path]] = []

    async def main() -> None:
        loop = asyncio.get_running_loop()

        def restore(**kwargs) -> None:
            loop.call_soon_threadsafe(caller[0].cancel, "stop")
            real_restore(**kwargs)

        monkeypatch.setattr(commit_module, "_restore_after_failed_publish", restore)
        caller.append(
            asyncio.create_task(
                _commit_movie(source, working, movie_file, session=session)
            )
        )
        with pytest.raises(asyncio.CancelledError, match="stop") as raised:
            await caller[0]
        assert raised.value.__cause__ is failure

    asyncio.run(main())
    assert source.read_bytes() == b"original"


def test_rollback_completes_under_cancelled_anyio_scope() -> None:
    class Session:
        completed = False

        async def rollback(self) -> None:
            await anyio.lowlevel.checkpoint()
            self.completed = True

    async def run() -> None:
        session = Session()
        with anyio.CancelScope() as scope:
            scope.cancel()
            await _rollback_db(session)  # type: ignore[arg-type]
        assert session.completed

    asyncio.run(run())


def test_stalled_rollback_is_bounded_and_invalidates_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.encode import commit

    monkeypatch.setattr(commit, "ROLLBACK_TIMEOUT_SECONDS", 0.01)

    class Session:
        def __init__(self) -> None:
            self.release = asyncio.Event()
            self.invalidated = False

        async def rollback(self) -> None:
            await self.release.wait()

        async def invalidate(self) -> None:
            self.invalidated = True

    async def run() -> None:
        session = Session()
        # Watchdog only: an unbounded rollback waits for this release.
        watchdog = asyncio.get_running_loop().call_later(30, session.release.set)
        try:
            await _rollback_db(session)  # type: ignore[arg-type]
        finally:
            watchdog.cancel()
        assert not session.release.is_set()
        assert session.invalidated

    asyncio.run(run())
