from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from miramedia.encode.backends.abstract_encode_backend import (
    AbstractEncodeBackend,
    EncodeArtifact,
    EncodeHandle,
    EncodeProgress,
    EncodeWork,
)
from miramedia.encode.config import HardwareEncodeConfig
from miramedia.encode.ffmpeg import build_ffmpeg_cmd, parse_progress_line


class NativeEncodeBackend(AbstractEncodeBackend):
    name = "native"

    hardware: HardwareEncodeConfig | None = None

    def __init__(self, executable: str | None = None) -> None:
        self.executable = executable or shutil.which("ffmpeg") or "ffmpeg"

    async def is_available(self) -> bool:
        if "/" not in self.executable:
            return shutil.which(self.executable) is not None
        return await asyncio.to_thread(Path(self.executable).is_file)

    async def start(self, work: EncodeWork) -> EncodeHandle:
        cmd = build_ffmpeg_cmd(
            ffmpeg=self.executable,
            source=work.source,
            working=work.working,
            snapshot=work.snapshot,
            source_height=work.source_height,
            hardware=self.hardware,
        )
        process: asyncio.subprocess.Process | None = None
        reader_task: asyncio.Task[None] | None = None
        stderr_task: asyncio.Task[None] | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            handle = EncodeHandle(work.job_id, work.working, process, {})
            reader_task = asyncio.create_task(
                self._read_progress(handle, work.duration_ms)
            )
            stderr_task = asyncio.create_task(self._drain_stderr(process.stderr))
            handle.reader_task = reader_task
            handle.stderr_task = stderr_task
        except BaseException:
            await self._reap_launched(process, reader_task, stderr_task)
            raise
        else:
            return handle

    async def _reap_launched(
        self,
        process: asyncio.subprocess.Process | None,
        reader_task: asyncio.Task[None] | None,
        stderr_task: asyncio.Task[None] | None,
    ) -> None:
        for task in (reader_task, stderr_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (reader_task, stderr_task) if task is not None),
            return_exceptions=True,
        )
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except TimeoutError:
            process.kill()
            await process.wait()

    async def _read_progress(
        self, handle: EncodeHandle, duration_ms: int | None
    ) -> None:
        process = handle.process
        if process is None or process.stdout is None:
            msg = "Encode process has no progress stream"
            raise RuntimeError(msg)
        async for raw in process.stdout:
            parsed = parse_progress_line(raw.decode(errors="replace"), duration_ms)
            if parsed:
                handle.progress = {**(handle.progress or {}), **parsed}

    async def _drain_stderr(self, stream: asyncio.StreamReader | None) -> None:
        if stream is not None:
            while await stream.read(65536):
                pass

    async def poll(self, handle: EncodeHandle) -> EncodeProgress:
        data = handle.progress or {}
        return EncodeProgress(
            float(data.get("percent", 0)),
            _float_or_none(data.get("fps")),
            data.get("speed"),
            data.get("out_time_ms"),
        )

    async def wait(self, handle: EncodeHandle) -> EncodeArtifact:
        if handle.process is None:
            msg = "Encode process is not running"
            raise RuntimeError(msg)
        code = await handle.process.wait()
        if handle.reader_task is not None:
            await handle.reader_task
        if handle.stderr_task is not None:
            await handle.stderr_task
        if code != 0:
            msg = f"ffmpeg exited with code {code}"
            raise RuntimeError(msg)
        size = await asyncio.to_thread(lambda: handle.working_path.stat().st_size)
        return EncodeArtifact(handle.working_path, size)

    async def cancel(self, handle: EncodeHandle) -> None:
        process = handle.process
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except TimeoutError:
            process.kill()
            await process.wait()


def _float_or_none(value: object) -> float | None:
    try:
        if isinstance(value, (int, float, str)) and value != "":
            return float(value)
    except (ValueError, TypeError):
        return None
    return None
