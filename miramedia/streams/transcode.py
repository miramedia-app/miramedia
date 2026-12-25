"""On-demand HLS packaging via ffmpeg for browsers that cannot direct-play.

Encodes into a per-run temp directory under ``hls_cache_root()`` and atomically
publishes to the final key directory on success. Multi-worker deployments may
encode the same source concurrently into different temp dirs (wasted CPU;
last-publish-wins is harmless when another worker already published).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from miramedia.config import MiraMediaConfig
from miramedia.owned_tasks import wait_owned

log = logging.getLogger(__name__)

_DIRECT_PLAY_EXTENSIONS = {".mp4", ".m4v", ".webm", ".mov"}
_HLS_SEGMENT_SECONDS = 4
_HLS_SEGMENT_TEMPLATE = "seg_%03d.ts"
# ``%03d`` is a minimum width: a film over about 67 minutes has ``seg_1000.ts``.
HLS_SEGMENT_NAME = re.compile(r"seg_[0-9]{3,}\.ts")
_HLS_CACHE_VERSION = "event-v3"
_HLS_POLL_INTERVAL_S = 0.25
_HLS_START_TIMEOUT_S = 120.0
_TMP_DIR_PREFIX = ".tmp-"
_TMP_REAP_AGE_S = 3600.0

_COMPLETE_MARKER = ".complete"

HlsState = Literal["unavailable", "ready", "busy", "missing"]

_inflight: dict[str, _InflightEntry] = {}
_inflight_lock = asyncio.Lock()
_warm_tasks: set[asyncio.Task[Path]] = set()
_readiness_tasks: set[asyncio.Task[None]] = set()
_hls_shutdown_pass: asyncio.Task[None] | None = None
_hls_shutdown_active = False
_hls_cleanup_errors: list[BaseException] = []
_TERMINATE_GRACE_S = 5.0
# ffmpeg writes a segment every few seconds. Without one for this long, it hangs.
_HLS_STALL_TIMEOUT_S = 300.0
_HLS_STALL_CHECK_S = 15.0
# A file that ffmpeg cannot read fails again: do not repeat it on each probe.
_HLS_RETRY_DELAY_S = 600.0
_failed_until: dict[str, float] = {}


@dataclass
class _InflightEntry:
    task: asyncio.Task[None]
    tmp_dir: Path


@dataclass
class _ProcessWait:
    """One retained ``proc.wait()`` thread for the lifetime of an encode owner."""

    task: asyncio.Task[int] | None = None
    owner_cancelled: bool = False

    def ensure(self, proc: subprocess.Popen[bytes]) -> asyncio.Task[int]:
        if self.task is None:
            self.task = asyncio.create_task(asyncio.to_thread(proc.wait))
        return self.task


def _complete_marker(out_dir: Path) -> Path:
    return out_dir / _COMPLETE_MARKER


def hls_cache_root() -> Path:
    root = Path(os.getenv("MIRAMEDIA_HLS_CACHE", "/app/images/hls"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def can_direct_play(path: Path) -> bool:
    return path.suffix.lower() in _DIRECT_PLAY_EXTENSIONS


def hls_transcode_available() -> bool:
    """Whether server-side HLS packaging is possible in this environment."""
    return shutil.which("ffmpeg") is not None


class HlsTranscodeError(RuntimeError):
    """Raised when HLS packaging cannot run (missing ffmpeg or encode failure)."""


class TranscodeLimitError(HlsTranscodeError):
    """The server already runs the permitted number of transcodes."""


def _record_failure(key: str) -> None:
    now = time.monotonic()
    for old in [k for k, until in _failed_until.items() if until <= now]:
        del _failed_until[old]
    _failed_until[key] = now + _HLS_RETRY_DELAY_S


def _failed_recently(key: str) -> bool:
    return _failed_until.get(key, 0.0) > time.monotonic()


def _limit_reached(key: str) -> bool:
    limit = MiraMediaConfig().streams.max_transcodes
    return limit > 0 and key not in _inflight and len(_inflight) >= limit


def hls_transcode_busy(source: Path) -> bool:
    """True when the limit stops a new transcode of this file."""
    return _limit_reached(cache_key_for(source))


def cache_key_for(path: Path) -> str:
    stat = path.stat()
    raw = (
        f"{_HLS_CACHE_VERSION}:{path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}"
    ).encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def playlist_path(source: Path) -> Path:
    return hls_cache_root() / cache_key_for(source) / "index.m3u8"


def segment_dir(source: Path) -> Path:
    return hls_cache_root() / cache_key_for(source)


def _dir_hls_started(out_dir: Path) -> bool:
    playlist = out_dir / "index.m3u8"
    if not playlist.is_file():
        return False
    return any(out_dir.glob("seg_*.ts"))


def hls_playlist_started(source: Path) -> bool:
    """True when a cached playlist and at least one segment exist (encode may still run)."""
    return _dir_hls_started(segment_dir(source))


def hls_playlist_ready(source: Path) -> bool:
    """True when a fully-encoded cached playlist exists (marker written on ffmpeg exit 0)."""
    out_dir = segment_dir(source)
    if not (out_dir / "index.m3u8").is_file():
        return False
    if not _complete_marker(out_dir).is_file():
        return False
    return any(out_dir.glob("seg_*.ts"))


def current_hls_dir(source: Path) -> Path | None:
    """Published cache dir, or the in-flight temp dir while encoding."""
    if hls_playlist_ready(source):
        return segment_dir(source)
    entry = _inflight.get(cache_key_for(source))
    if entry is not None and entry.tmp_dir.is_dir():
        return entry.tmp_dir
    out_dir = segment_dir(source)
    if _dir_hls_started(out_dir):
        return out_dir
    return None


def hls_state(source: Path) -> HlsState:
    """Tell what the server can do for this file now. Blocks: run it in a thread."""
    if not hls_transcode_available():
        return "unavailable"
    if hls_playlist_ready(source):
        return "ready"
    if hls_transcode_busy(source):
        return "busy"
    if _failed_recently(cache_key_for(source)):
        return "unavailable"
    return "missing"


def schedule_hls_warm(source: Path) -> None:
    """Encode HLS in the background; never blocks the caller."""
    task = asyncio.create_task(ensure_hls_playlist(source))
    _warm_tasks.add(task)

    def _on_done(t: asyncio.Task[Path]) -> None:
        _warm_tasks.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is None:
            return
        if isinstance(exc, TranscodeLimitError):
            log.info("Background HLS warm skipped for %s: %s", source.name, exc)
        elif isinstance(exc, HlsTranscodeError):
            log.error("Background HLS warm failed for %s: %s", source.name, exc)
        else:
            log.error("Background HLS warm crashed for %s", source.name, exc_info=exc)

    task.add_done_callback(_on_done)


def _ffmpeg_cmd(ffmpeg: str, source: Path, out_dir: Path, playlist: Path) -> list[str]:
    return [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-nostats",
        "-i",
        # ``file:`` keeps ffmpeg from reading a name with a colon as a protocol.
        f"file:{source}",
        # Subtitles have their own route.
        "-sn",
        "-c:v",
        "libx264",
        # Browsers cannot decode H.264 with 10 bits.
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-f",
        "hls",
        "-hls_time",
        str(_HLS_SEGMENT_SECONDS),
        "-hls_playlist_type",
        "event",
        "-hls_flags",
        "independent_segments",
        "-hls_segment_filename",
        str(out_dir / _HLS_SEGMENT_TEMPLATE),
        str(playlist),
    ]


def _reap_stale_tmp_dirs() -> None:
    root = hls_cache_root()
    now = time.time()
    for path in root.iterdir():
        if not path.name.startswith(_TMP_DIR_PREFIX) or not path.is_dir():
            continue
        newest_mtime = _newest_file_mtime(path)
        if newest_mtime is None:
            try:
                newest_mtime = path.stat().st_mtime
            except OSError:
                continue
        if now - newest_mtime > _TMP_REAP_AGE_S:
            shutil.rmtree(path, ignore_errors=True)


def _newest_file_mtime(directory: Path) -> float | None:
    newest: float | None = None
    for file_path in directory.rglob("*"):
        if not file_path.is_file():
            continue
        try:
            mtime = file_path.stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    return newest


def _publish_tmp_dir(tmp_dir: Path, out_dir: Path) -> None:
    """Atomically move a completed temp encode into the final cache slot."""
    if _complete_marker(out_dir).is_file():
        # TOCTOU: another worker may publish between the check and replace — acceptable.
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    tmp_dir.replace(out_dir)


def _retained_task_pending(task: asyncio.Task[object] | None) -> bool:
    """A finished cancellation has no result to retrieve and must not be awaited again."""
    return task is not None and not (task.done() and task.cancelled())


def _record_cleanup_error(exc: BaseException) -> None:
    log.error("HLS encode cleanup failed", exc_info=exc)
    if _hls_shutdown_active:
        _hls_cleanup_errors.append(exc)


async def _shield_until_done[T](
    task: asyncio.Task[T],
    on_cancel: Callable[[], Coroutine[Any, Any, None]] | None = None,
) -> T:
    """Await ``task`` without cancelling it, also while the caller is cancelled."""
    if asyncio.current_task() is None:
        msg = "HLS ownership requires a running task"
        raise RuntimeError(msg)
    cancel_action: asyncio.Task[None] | None = None
    callback_error: BaseException | None = None

    async def _consume_cancel_action() -> None:
        nonlocal callback_error
        if cancel_action is None or callback_error is not None:
            return
        while not cancel_action.done():
            try:
                await asyncio.shield(cancel_action)
            except asyncio.CancelledError:
                continue
            except Exception as exc:
                if not (
                    cancel_action.done()
                    and not cancel_action.cancelled()
                    and cancel_action.exception() is exc
                ):
                    callback_error = exc
                    _record_cleanup_error(exc)
                    return
        if cancel_action.cancelled():
            return
        action_error = cancel_action.exception()
        if action_error is not None:
            callback_error = action_error
            _record_cleanup_error(action_error)

    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if on_cancel is not None and cancel_action is None:
                cancel_action = asyncio.create_task(on_cancel())
            await _consume_cancel_action()
        except Exception as exc:
            if task.done() and not task.cancelled() and task.exception() is exc:
                break
            raise
    await _consume_cancel_action()
    if task.cancelled():
        raise asyncio.CancelledError
    error = task.exception()
    if error is not None:
        raise error
    if callback_error is not None:
        raise asyncio.CancelledError
    return task.result()


async def _wait_for_exit(wait_task: asyncio.Task[int], remaining: float) -> None:
    """Wait up to ``remaining`` seconds for the process; cancelling this keeps ``wait_task``."""
    await asyncio.wait_for(asyncio.shield(wait_task), timeout=remaining)


async def _request_process_stop(
    proc: subprocess.Popen[bytes],
    process_wait: _ProcessWait,
) -> None:
    """Terminate, keep one wait task through the grace period, then kill if needed."""
    if proc.poll() is not None:
        wait_task = process_wait.task
        if wait_task is not None and not wait_task.done():
            await _shield_until_done(wait_task)
        return
    proc.terminate()
    wait_task = process_wait.ensure(proc)
    deadline = time.monotonic() + _TERMINATE_GRACE_S

    async def _note_cancel() -> None:
        process_wait.owner_cancelled = True

    while proc.poll() is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            await _wait_for_exit(wait_task, remaining)
        except TimeoutError:
            break
        except asyncio.CancelledError:
            process_wait.owner_cancelled = True
    if proc.poll() is None:
        proc.kill()
    await _shield_until_done(wait_task, on_cancel=_note_cancel)


async def _wait_for_playlist_start(
    proc: subprocess.Popen[bytes],
    *,
    out_dir: Path,
    process_wait: _ProcessWait,
) -> None:
    """Return once the first segment exists; ffmpeg keeps running in the background."""
    deadline = time.monotonic() + _HLS_START_TIMEOUT_S
    while time.monotonic() < deadline:
        if _dir_hls_started(out_dir):
            return
        if proc.poll() is not None:
            break
        await asyncio.sleep(_HLS_POLL_INTERVAL_S)

    if _dir_hls_started(out_dir):
        return

    if proc.poll() is None:
        await _request_process_stop(proc, process_wait)

    if process_wait.owner_cancelled:
        raise asyncio.CancelledError
    if _dir_hls_started(out_dir):
        return
    msg = "HLS transcode failed or timed out waiting for first segment"
    raise HlsTranscodeError(msg)


async def _wait_until_hls_playable(
    source: Path,
    encode_task: asyncio.Task[None],
    tmp_dir: Path,
) -> None:
    """Return once the first segment exists; observe encode failures."""
    out_dir = await asyncio.to_thread(segment_dir, source)
    while True:
        if _dir_hls_started(tmp_dir) or _dir_hls_started(out_dir):
            return
        if encode_task.done():
            exc = encode_task.exception()
            if exc is not None and not isinstance(
                exc, (asyncio.CancelledError, HlsTranscodeError)
            ):
                log.error(
                    "HLS encode task failed for %s",
                    source.name,
                    exc_info=exc,
                )
            await encode_task
            if _dir_hls_started(tmp_dir) or _dir_hls_started(out_dir):
                return
            msg = "HLS playlist missing after transcode"
            raise HlsTranscodeError(msg)
        await asyncio.sleep(_HLS_POLL_INTERVAL_S)


def _resolve_playlist_path(source: Path, tmp_dir: Path) -> Path:
    if hls_playlist_ready(source):
        return segment_dir(source) / "index.m3u8"
    if _dir_hls_started(tmp_dir):
        playlist = tmp_dir / "index.m3u8"
        if playlist.is_file():
            return playlist
    published = segment_dir(source) / "index.m3u8"
    if published.is_file():
        return published
    return segment_dir(source) / "index.m3u8"


def _close_stderr(proc: subprocess.Popen[bytes]) -> None:
    stderr = proc.stderr
    if stderr is None:
        return
    try:
        stderr.close()
    except OSError:
        pass


async def _read_process_stderr(proc: subprocess.Popen[bytes]) -> bytes:
    stderr = proc.stderr
    if stderr is None:
        return b""
    return await asyncio.to_thread(stderr.read)


def _output_tail(stderr_task: asyncio.Task[bytes]) -> str:
    if stderr_task.cancelled() or stderr_task.exception() is not None:
        return "no output"
    return stderr_task.result().decode(errors="replace")[-2000:] or "no output"


async def _finish_hls_drain(
    proc: subprocess.Popen[bytes],
    stderr_task: asyncio.Task[bytes],
    process_wait: _ProcessWait,
    *,
    source: Path,
    tmp_dir: Path,
    out_dir: Path,
    publish_ok: list[bool],
) -> None:
    """Await the retained stderr read and process wait. Publish only while allowed."""

    async def _disallow_publish() -> None:
        publish_ok[0] = False
        process_wait.owner_cancelled = True
        await _request_process_stop(proc, process_wait)

    err = await _shield_until_done(stderr_task, on_cancel=_disallow_publish)
    _close_stderr(proc)
    code = await _shield_until_done(
        process_wait.ensure(proc),
        on_cancel=_disallow_publish,
    )
    current = asyncio.current_task()
    if current is not None and current.cancelling() > 0:
        publish_ok[0] = False
    if not publish_ok[0]:
        return
    if code == 0:
        _complete_marker(tmp_dir).touch()
        try:
            await asyncio.to_thread(_publish_tmp_dir, tmp_dir, out_dir)
        except OSError:
            log.exception(
                "HLS publish failed for %s",
                source.name,
            )
    else:
        msg = f"HLS background encode failed for {source.name} (exit code {code})"
        if err:
            msg = f"{msg}: {err.decode(errors='replace')[-2000:]}"
        log.error(msg)
        _record_failure(out_dir.name)


async def _cleanup_owned_hls_process(
    proc: subprocess.Popen[bytes],
    stderr_task: asyncio.Task[bytes] | None,
    drain_task: asyncio.Task[None] | None,
    process_wait: _ProcessWait,
    *,
    tmp_dir: Path,
) -> None:
    """Stop the child, finish the retained read, close stderr, then remove this temp dir."""
    while True:
        try:
            await _request_process_stop(proc, process_wait)
            if stderr_task is not None and _retained_task_pending(stderr_task):
                await _shield_until_done(stderr_task)
            _close_stderr(proc)
            process_task = process_wait.task
            if process_task is not None and _retained_task_pending(process_task):
                await _shield_until_done(process_task)
            if drain_task is not None and _retained_task_pending(drain_task):
                await _shield_until_done(drain_task)
            if await asyncio.to_thread(tmp_dir.is_dir):
                await asyncio.to_thread(shutil.rmtree, tmp_dir)
        except asyncio.CancelledError:
            continue
        except Exception as exc:
            _record_cleanup_error(exc)
            return
        else:
            return


async def _stop_when_stalled(
    proc: subprocess.Popen[bytes], source: Path, tmp_dir: Path
) -> None:
    """Stop ffmpeg when it writes nothing more, for example on a dead mount."""
    asked = False
    while proc.poll() is None:
        await asyncio.sleep(_HLS_STALL_CHECK_S)
        newest = await asyncio.to_thread(_newest_file_mtime, tmp_dir)
        if newest is None or time.time() - newest < _HLS_STALL_TIMEOUT_S:
            continue
        if proc.poll() is not None:
            return
        if asked:
            proc.kill()
            return
        log.error("HLS encode of %s writes no more data; stop it", source.name)
        proc.terminate()
        asked = True


async def _encode_hls(source: Path, key: str, tmp_dir: Path) -> None:
    """Encode one source, and leave no temporary directory behind."""
    try:
        await _run_hls_encode(source, tmp_dir)
    except HlsTranscodeError:
        _record_failure(key)
        raise
    finally:
        # A published encode moved this directory away.
        await wait_owned(
            asyncio.create_task(
                asyncio.to_thread(shutil.rmtree, tmp_dir, ignore_errors=True)
            )
        )


async def _run_hls_encode(source: Path, tmp_dir: Path) -> None:
    out_dir = await asyncio.to_thread(segment_dir, source)
    if await asyncio.to_thread(hls_playlist_ready, source):
        return

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        msg = "ffmpeg not available for transcoding"
        raise HlsTranscodeError(msg)

    await asyncio.to_thread(_reap_stale_tmp_dirs)

    await asyncio.to_thread(tmp_dir.mkdir, parents=True, exist_ok=True)
    playlist = tmp_dir / "index.m3u8"
    cmd = _ffmpeg_cmd(ffmpeg, source, tmp_dir, playlist)

    def _popen() -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603 — trusted args, no shell
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    publish_ok = [True]
    owner_cancel = [False]
    proc: subprocess.Popen[bytes] | None = None
    stderr_task: asyncio.Task[bytes] | None = None
    drain_task: asyncio.Task[None] | None = None
    process_wait = _ProcessWait()
    stall_task: asyncio.Task[None] | None = None

    async def _on_owner_cancel() -> None:
        owner_cancel[0] = True
        publish_ok[0] = False
        if proc is not None:
            await _request_process_stop(proc, process_wait)

    async def _cleanup_cancelled() -> None:
        if proc is None:
            return
        publish_ok[0] = False
        await _cleanup_owned_hls_process(
            proc,
            stderr_task,
            drain_task,
            process_wait,
            tmp_dir=tmp_dir,
        )

    spawn_task = asyncio.create_task(asyncio.to_thread(_popen))
    try:
        proc = await _shield_until_done(spawn_task, on_cancel=_on_owner_cancel)
    except asyncio.CancelledError:
        owner_cancel[0] = True
        await _cleanup_cancelled()
        raise
    except Exception as exc:
        if owner_cancel[0]:
            log.exception(
                "HLS spawn failed during cancellation for %s",
                source.name,
                exc_info=exc,
            )
            raise asyncio.CancelledError from exc
        raise
    if owner_cancel[0]:
        stderr_task = asyncio.create_task(_read_process_stderr(proc))
        await _cleanup_cancelled()
        raise asyncio.CancelledError

    stderr_task = asyncio.create_task(_read_process_stderr(proc))

    try:
        await _wait_for_playlist_start(proc, out_dir=tmp_dir, process_wait=process_wait)
        owner_stopped = owner_cancel[0] or process_wait.owner_cancelled
        if not owner_stopped:
            log.info("HLS ready for playback: %s", source.name)
            drain_task = asyncio.create_task(
                _finish_hls_drain(
                    proc,
                    stderr_task,
                    process_wait,
                    source=source,
                    tmp_dir=tmp_dir,
                    out_dir=out_dir,
                    publish_ok=publish_ok,
                )
            )
            stall_task = asyncio.create_task(_stop_when_stalled(proc, source, tmp_dir))
            # Keep this task alive until ffmpeg exits. Waiters return earlier.
            await _shield_until_done(drain_task, on_cancel=_on_owner_cancel)
            owner_stopped = owner_cancel[0] or process_wait.owner_cancelled
    except asyncio.CancelledError:
        owner_cancel[0] = True
        await _cleanup_cancelled()
        raise
    except BaseException as exc:
        publish_ok[0] = False
        await _cleanup_owned_hls_process(
            proc,
            stderr_task,
            drain_task,
            process_wait,
            tmp_dir=tmp_dir,
        )
        if isinstance(exc, HlsTranscodeError) and stderr_task.done():
            log.error(  # noqa: TRY400 — the caller logs the exception
                "ffmpeg made no HLS segment for %s: %s",
                source.name,
                _output_tail(stderr_task),
            )
        raise
    finally:
        if stall_task is not None:
            stall_task.cancel()
    if owner_stopped:
        await _cleanup_cancelled()
        raise asyncio.CancelledError


async def _settle_owned_tasks(
    tasks: list[asyncio.Task[object]],
) -> list[BaseException]:
    pending = {task for task in tasks if not task.done()}
    while pending:
        try:
            _, pending = await asyncio.wait(pending)
        except asyncio.CancelledError:
            continue
    failures: list[BaseException] = []
    for task in tasks:
        if task.cancelled():
            continue
        exc = task.exception()
        if exc is not None and not isinstance(exc, asyncio.CancelledError):
            failures.append(exc)
    return failures


async def _shutdown_hls_impl() -> None:
    global _hls_shutdown_active
    _hls_cleanup_errors.clear()
    _hls_shutdown_active = True
    try:
        owned: list[asyncio.Task[object]] = [
            entry.task for entry in list(_inflight.values())
        ]
        owned.extend(list(_warm_tasks))
        owned.extend(list(_readiness_tasks))
        for task in owned:
            task.cancel()
        failures = await _settle_owned_tasks(owned)
        failures.extend(_hls_cleanup_errors)
        if failures:
            raise failures[0]
    finally:
        _hls_shutdown_active = False
        _hls_cleanup_errors.clear()
        _inflight.clear()
        _warm_tasks.clear()
        _readiness_tasks.clear()


async def shutdown_hls_transcode() -> None:
    """Cancel and settle owned HLS encode, warm, and readiness work."""
    global _hls_shutdown_pass
    if _hls_shutdown_pass is None:
        _hls_shutdown_pass = asyncio.create_task(_shutdown_hls_impl())
    pass_task = _hls_shutdown_pass
    try:
        await wait_owned(pass_task)
    finally:
        if _hls_shutdown_pass is pass_task:
            _hls_shutdown_pass = None


async def ensure_hls_playlist(source: Path) -> Path:
    """Build (or reuse) an HLS playlist. Returns once the first segment is playable."""
    # The source can be on a slow mount: keep its checks off the event loop.
    if await asyncio.to_thread(hls_playlist_ready, source):
        return await asyncio.to_thread(playlist_path, source)

    if _hls_shutdown_active:
        msg = "HLS transcode shutdown in progress"
        raise HlsTranscodeError(msg)

    key = await asyncio.to_thread(cache_key_for, source)
    async with _inflight_lock:
        if _hls_shutdown_active:
            msg = "HLS transcode shutdown in progress"
            raise HlsTranscodeError(msg)
        entry = _inflight.get(key)
        if entry is None:
            if _failed_recently(key):
                msg = (
                    "The conversion of this file failed. Try again in a few minutes, "
                    "or download the file."
                )
                raise HlsTranscodeError(msg)
            if _limit_reached(key):
                msg = (
                    "The server already converts other videos. "
                    "Try again in a few minutes."
                )
                raise TranscodeLimitError(msg)
            tmp_dir = hls_cache_root() / f"{_TMP_DIR_PREFIX}{key}-{uuid4().hex[:8]}"
            task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
            entry = _InflightEntry(task=task, tmp_dir=tmp_dir)
            _inflight[key] = entry

            def _cleanup(t: asyncio.Task[None], *, _key: str = key) -> None:
                # Done-callbacks run on the loop; dict ops are atomic there, so
                # no need to take the async lock (and we can't await here).
                current = _inflight.get(_key)
                if current is not None and current.task is t:
                    _inflight.pop(_key, None)

            task.add_done_callback(_cleanup)

    readiness = asyncio.create_task(
        _wait_until_hls_playable(source, entry.task, entry.tmp_dir)
    )
    _readiness_tasks.add(readiness)
    readiness.add_done_callback(_readiness_tasks.discard)

    # A waiter may be cancelled on client disconnect; shield so cancellation stays
    # local to that waiter and never kills the shared encode. Wait only until the
    # first segment is playable — not until ffmpeg finishes.
    try:
        await asyncio.shield(readiness)
    finally:
        if readiness.done():
            _readiness_tasks.discard(readiness)

    return await asyncio.to_thread(_resolve_playlist_path, source, entry.tmp_dir)


_SWEEP_RECENCY_S = 3600.0
_STALE_INCOMPLETE_AGE_S = 3600.0
_LASTREAD_NAME = ".lastread"
_LASTREAD_TOUCH_INTERVAL_S = 60.0
# Never reap dirs read within this window during tier-two budget pressure.
_TIER_TWO_RECENCY_FLOOR_S = 300.0


def _lastread_path(dir_path: Path) -> Path:
    return dir_path / _LASTREAD_NAME


def _touch_last_read(dir_path: Path) -> None:
    """Update ``.lastread`` mtime so sweeps see recent playback on noatime mounts."""
    path = _lastread_path(dir_path)
    now = time.time()
    if path.is_file():
        try:
            if now - path.stat().st_mtime < _LASTREAD_TOUCH_INTERVAL_S:
                return
        except OSError:
            pass
    path.touch()


def _lastread_mtime(dir_path: Path) -> float:
    path = _lastread_path(dir_path)
    try:
        if path.is_file():
            return path.stat().st_mtime
    except OSError:
        pass
    return 0.0


def _cache_key_for_dir(dir_path: Path) -> str | None:
    name = dir_path.name
    if name.startswith(_TMP_DIR_PREFIX):
        rest = name[len(_TMP_DIR_PREFIX) :]
        if len(rest) < 32:
            return None
        return rest[:32]
    if len(name) == 32 and all(ch in "0123456789abcdef" for ch in name.lower()):
        return name
    return None


def _dir_cache_stats(dir_path: Path) -> tuple[int, float, float]:
    total = 0
    newest_mtime = 0.0
    newest_atime = 0.0
    for file_path in dir_path.rglob("*"):
        if not file_path.is_file():
            continue
        if file_path.name == _LASTREAD_NAME:
            continue
        try:
            stat = file_path.stat()
        except OSError:
            continue
        total += stat.st_size
        newest_mtime = max(newest_mtime, stat.st_mtime)
        newest_atime = max(newest_atime, stat.st_atime)
    if total == 0 and newest_mtime == 0.0:
        try:
            stat = dir_path.stat()
        except OSError:
            return 0, 0.0, 0.0
        newest_mtime = stat.st_mtime
        newest_atime = stat.st_atime
    return total, newest_mtime, newest_atime


def _is_inflight_cache_dir(
    dir_path: Path,
    inflight_tmp_dirs: set[Path],
    inflight_keys: set[str],
) -> bool:
    resolved = dir_path.resolve()
    if resolved in inflight_tmp_dirs:
        return True
    key = _cache_key_for_dir(dir_path)
    return key is not None and key in inflight_keys


def sweep_hls_cache(max_bytes: int, max_age_s: float) -> dict[str, int]:
    """Delete expired and over-budget HLS cache directories.

    Recency uses ``.lastread`` mtime (written on segment GET) plus newest atime
    (mtime fallback) so dirs actively streamed are not evicted on noatime mounts.
    """
    now = time.time()
    root = hls_cache_root()
    inflight_tmp_dirs = {e.tmp_dir.resolve() for e in list(_inflight.values())}
    inflight_keys = set(_inflight)
    candidates: list[tuple[Path, int, float, bool, bool]] = []
    tier_two: list[tuple[Path, int, float]] = []
    total_bytes = 0
    skipped_recent_dirs = 0

    for dir_path in root.iterdir():
        if not dir_path.is_dir():
            continue
        if _cache_key_for_dir(dir_path) is None:
            continue

        size, newest_mtime, newest_atime = _dir_cache_stats(dir_path)
        total_bytes += size

        if _is_inflight_cache_dir(dir_path, inflight_tmp_dirs, inflight_keys):
            continue

        recency_ts = newest_atime if newest_atime > 0 else newest_mtime
        lastread_mtime = _lastread_mtime(dir_path)
        if lastread_mtime > recency_ts:
            recency_ts = lastread_mtime

        is_recent = recency_ts > 0 and now - recency_ts < _SWEEP_RECENCY_S
        if is_recent:
            skipped_recent_dirs += 1
            tier_two.append((dir_path, size, recency_ts))
            continue

        complete = _complete_marker(dir_path).is_file()
        stale_incomplete = (
            not complete
            and newest_mtime > 0
            and (now - newest_mtime >= _STALE_INCOMPLETE_AGE_S)
        )
        if not complete and not stale_incomplete:
            continue

        expired = newest_mtime > 0 and (now - newest_mtime > max_age_s)
        candidates.append((dir_path, size, newest_mtime, expired, stale_incomplete))

    to_delete: list[Path] = [
        path
        for path, _, _, expired, stale_incomplete in candidates
        if expired or stale_incomplete
    ]
    freed_bytes = sum(
        size
        for path, size, _, expired, stale_incomplete in candidates
        if expired or stale_incomplete
    )
    remaining_bytes = total_bytes - freed_bytes

    if remaining_bytes > max_bytes:
        budget_candidates = sorted(
            [
                (path, size, mtime)
                for path, size, mtime, expired, stale_incomplete in candidates
                if not expired and not stale_incomplete
            ],
            key=lambda item: item[2],
        )
        for path, size, _mtime in budget_candidates:
            if remaining_bytes <= max_bytes:
                break
            to_delete.append(path)
            freed_bytes += size
            remaining_bytes -= size

    if remaining_bytes > max_bytes:
        tier_two_candidates = sorted(
            [
                (path, size, recency_ts)
                for path, size, recency_ts in tier_two
                if now - recency_ts >= _TIER_TWO_RECENCY_FLOOR_S
            ],
            key=lambda item: item[2],
        )
        if tier_two_candidates:
            log.warning(
                "HLS cache over budget (%d bytes); evicting %d recent dir(s) "
                "older than %.0f s",
                remaining_bytes,
                len(tier_two_candidates),
                _TIER_TWO_RECENCY_FLOOR_S,
            )
            for path, size, _recency_ts in tier_two_candidates:
                if remaining_bytes <= max_bytes:
                    break
                to_delete.append(path)
                freed_bytes += size
                remaining_bytes -= size

    if remaining_bytes > max_bytes:
        log.warning(
            "HLS cache still over budget after sweep (%d bytes remaining, limit %d)",
            remaining_bytes,
            max_bytes,
        )

    deleted_dirs = 0
    for path in to_delete:
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            deleted_dirs += 1

    return {
        "deleted_dirs": deleted_dirs,
        "freed_bytes": freed_bytes,
        "remaining_bytes": remaining_bytes,
        "skipped_recent_dirs": skipped_recent_dirs,
    }
