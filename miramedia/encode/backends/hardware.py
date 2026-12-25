from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.encode.backends.native import NativeEncodeBackend
from miramedia.encode.ffmpeg import hardware_input_args, hardware_video_args

if TYPE_CHECKING:
    from miramedia.encode.config import HardwareEncodeConfig

log = logging.getLogger(__name__)

_TEST_TIMEOUT_SECONDS = 20
# A graphics driver can start later than the app, so a failure is tested again.
_GOOD_SECONDS, _BAD_SECONDS = 600, 60
_tests: dict[tuple[str, ...], tuple[float, bool]] = {}


class HardwareEncodeBackend(NativeEncodeBackend):
    """ffmpeg with the video encoder of a graphics processor."""

    name = "hardware"

    def __init__(
        self, config: HardwareEncodeConfig, video_codec: str, executable: str = ""
    ) -> None:
        super().__init__(executable or None)
        self.hardware = config
        self._config = config
        self.video_codec = video_codec

    async def is_available(self) -> bool:
        """Encode one second of a black picture.

        Only this shows that the device, its permissions, its driver, and the
        codec work. Each job of a queue would fail without this test.
        """
        if not await super().is_available():
            return False
        command = (
            self.executable,
            *("-hide_banner", "-v", "error"),
            *hardware_input_args(self._config),
            *("-f", "lavfi", "-i", "color=black:s=640x360:r=10:d=1"),
            *hardware_video_args(self._config, self.video_codec),
            *("-f", "null", "-"),
        )
        known = _tests.get(command)
        if known is not None and time.monotonic() < known[0]:
            return known[1]
        works = await self._run_test(command)
        limit = _GOOD_SECONDS if works else _BAD_SECONDS
        _tests[command] = (time.monotonic() + limit, works)
        return works

    async def _run_test(self, command: tuple[str, ...]) -> bool:
        encoder = self._config.encoder
        if encoder == "vaapi" and not await asyncio.to_thread(
            Path(self._config.device).exists
        ):
            log.warning("The device %s does not exist", self._config.device)
            return False
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(_TEST_TIMEOUT_SECONDS):
                _, stderr = await process.communicate()
        except TimeoutError:
            log.warning("The test of the %s encoder did not end", encoder)
            return False
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode != 0:
            log.warning(
                "The %s encoder does not work: %s",
                encoder,
                stderr.decode(errors="replace")[-600:].strip(),
            )
        return process.returncode == 0
