"""The encode backend for graphics processors."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from miramedia.config import MiraMediaConfig
from miramedia.encode.backends import hardware as hardware_module
from miramedia.encode.backends.hardware import HardwareEncodeBackend
from miramedia.encode.backends.native import NativeEncodeBackend
from miramedia.encode.config import EncodeConfig, HardwareEncodeConfig
from miramedia.encode.ffmpeg import build_ffmpeg_cmd
from miramedia.encode.manager import EncodeManager
from miramedia.encode.service import policy_snapshot


def _command(hardware: HardwareEncodeConfig, **snapshot: object) -> list[str]:
    return build_ffmpeg_cmd(
        ffmpeg="ffmpeg",
        source=Path("in.mkv"),
        working=Path("out.mp4"),
        snapshot={"crf": 30, "max_height": 1080, **snapshot},
        source_height=2160,
        hardware=hardware,
    )


def _after(command: list[str], option: str) -> str:
    return command[command.index(option) + 1]


def test_vaapi_uploads_the_scaled_picture_to_the_device() -> None:
    hardware = HardwareEncodeConfig(device="/dev/dri/renderD129", low_power=True)
    command = _command(hardware)
    assert command.index("-vaapi_device") < command.index("-i")
    assert _after(command, "-vaapi_device") == "/dev/dri/renderD129"
    assert _after(command, "-vf") == "scale=-2:1080,format=nv12,hwupload"
    assert _after(command, "-c:v") == "h264_vaapi"
    assert _after(command, "-qp") == "30"
    assert _after(command, "-low_power") == "1"


def test_nvenc_keeps_ten_bits_only_with_h265() -> None:
    hardware = HardwareEncodeConfig(encoder="nvenc")
    assert _after(_command(hardware), "-vf") == "scale=-2:1080,format=nv12"
    command = _command(hardware, target_video_codec="h265", max_height=0)
    assert _after(command, "-vf") == "format=nv12|p010le"
    assert _after(command, "-c:v") == "hevc_nvenc"
    assert _after(command, "-cq") == "30"


@pytest.mark.parametrize(("quality", "scale"), [(1, "98"), (24, "54"), (51, "2")])
def test_videotoolbox_turns_the_quality_scale(quality: int, scale: str) -> None:
    hardware = HardwareEncodeConfig(encoder="videotoolbox")
    assert _after(_command(hardware, crf=quality), "-q:v") == scale


@pytest.mark.parametrize(
    "values",
    [
        {"encoder": "libx264"},
        {"device": "/dev/sda"},
        {"device": "/dev/dri/renderD128 -f"},
        {"quality": 0},
    ],
)
def test_unsafe_or_unknown_values_are_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        HardwareEncodeConfig.model_validate(values)


def test_hdr_needs_h265() -> None:
    values = {"reencode_hdr": True, "hardware": {"enabled": True}}
    with pytest.raises(ValidationError, match="h265"):
        EncodeConfig.model_validate(values)
    EncodeConfig.model_validate({**values, "target_video_codec": "h265"})


def test_the_hardware_comes_first_and_changes_the_rules_of_a_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = EncodeConfig.model_validate(
        {
            "native": {"enabled": True},
            "hardware": {"enabled": True, "encoder": "nvenc", "quality": 28},
        }
    )
    monkeypatch.setattr(MiraMediaConfig(), "encode", cfg)
    assert isinstance(EncodeManager().active(), HardwareEncodeBackend)
    assert policy_snapshot(cfg)["preset"] == "nvenc"
    assert policy_snapshot(cfg)["crf"] == 28

    cfg.hardware.enabled = False
    assert type(EncodeManager().active()) is NativeEncodeBackend
    # The old jobs have these keys. Another key would start each failed job again.
    assert set(policy_snapshot(cfg)) == {
        *(set(EncodeConfig.model_fields) - {"native", "hardware"}),
        *("crf", "preset"),
    }


@pytest.mark.parametrize("code", [0, 1])
def test_a_real_encode_decides_if_the_hardware_works(
    monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    commands: list[tuple[str, ...]] = []

    async def start(*command: str, **_: object) -> object:
        commands.append(command)

        async def communicate() -> tuple[None, bytes]:
            return None, b"no device"

        return SimpleNamespace(returncode=code, communicate=communicate)

    monkeypatch.setattr(hardware_module, "_tests", {})
    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)

    async def _run() -> None:
        config = HardwareEncodeConfig(encoder="nvenc")
        for _ in range(2):
            backend = HardwareEncodeBackend(config, "h265", executable=__file__)
            assert await backend.is_available() is (code == 0)

    asyncio.run(_run())
    # The second question uses the stored answer.
    assert len(commands) == 1
    assert "hevc_nvenc" in commands[0]


def test_vaapi_without_the_device_is_not_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hardware_module, "_tests", {})
    config = HardwareEncodeConfig(device="/dev/dri/renderD999")
    backend = HardwareEncodeBackend(config, "h264", executable=__file__)
    assert asyncio.run(backend.is_available()) is False
