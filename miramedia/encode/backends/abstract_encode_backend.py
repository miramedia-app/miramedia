from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from uuid import UUID


@dataclass(frozen=True)
class EncodeWork:
    job_id: UUID
    source: Path
    working: Path
    snapshot: dict
    source_height: int | None
    duration_ms: int | None


@dataclass
class EncodeHandle:
    job_id: UUID
    working_path: Path
    process: asyncio.subprocess.Process | None = None
    progress: dict | None = None
    reader_task: asyncio.Task | None = None
    stderr_task: asyncio.Task | None = None


@dataclass(frozen=True)
class EncodeProgress:
    percent: float
    fps: float | None
    speed: str | None
    out_time_ms: int | None


@dataclass(frozen=True)
class EncodeArtifact:
    path: Path
    size_bytes: int


class AbstractEncodeBackend(ABC):
    """A transcode engine. MiraMedia owns queue, policy, verify, and commit."""

    implemented: ClassVar[bool] = True

    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def is_available(self) -> bool: ...

    @abstractmethod
    async def start(self, work: EncodeWork) -> EncodeHandle: ...

    @abstractmethod
    async def poll(self, handle: EncodeHandle) -> EncodeProgress: ...

    @abstractmethod
    async def wait(self, handle: EncodeHandle) -> EncodeArtifact: ...

    @abstractmethod
    async def cancel(self, handle: EncodeHandle) -> None: ...
