"""Taskiq scan hook for the encode queue."""

from miramedia.encode.service import EncodeService
from miramedia.scheduler_tasks.locks import run_unless_locked


async def _scan() -> None:
    await EncodeService(None).scan_library()


async def scan_encode_queue() -> None:
    await run_unless_locked(
        "encode-scan", _scan, skip_message="Encode scan already running; skipping"
    )
