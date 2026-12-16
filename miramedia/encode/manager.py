from miramedia.config import MiraMediaConfig
from miramedia.encode.backends.abstract_encode_backend import AbstractEncodeBackend
from miramedia.encode.backends.native import NativeEncodeBackend


class EncodeManager:
    """Select the one enabled local encode backend."""

    def active(self) -> AbstractEncodeBackend | None:
        if MiraMediaConfig().encode.native.enabled:
            return NativeEncodeBackend()
        return None
