from miramedia.config import MiraMediaConfig
from miramedia.encode.backends.abstract_encode_backend import AbstractEncodeBackend
from miramedia.encode.backends.hardware import HardwareEncodeBackend
from miramedia.encode.backends.native import NativeEncodeBackend


class EncodeManager:
    """Select the encode backend. The hardware comes first when both are on."""

    def active(self) -> AbstractEncodeBackend | None:
        cfg = MiraMediaConfig().encode
        if cfg.hardware.enabled:
            return HardwareEncodeBackend(cfg.hardware, cfg.target_video_codec)
        if cfg.native.enabled:
            return NativeEncodeBackend()
        return None
