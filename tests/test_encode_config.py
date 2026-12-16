import pytest
from pydantic import ValidationError

from miramedia.encode.config import EncodeConfig, NativeEncodeConfig


def test_native_backend_controls_derived_enabled() -> None:
    assert EncodeConfig().enabled is False
    assert EncodeConfig(native=NativeEncodeConfig(enabled=True)).enabled is True


def test_only_native_backend_is_configured() -> None:
    config = EncodeConfig()
    assert not hasattr(config, "tdarr")
    assert not hasattr(config, "unmanic")
    with pytest.raises(ValidationError):
        EncodeConfig.model_validate({"enabled": True})
    with pytest.raises(ValidationError):
        EncodeConfig.model_validate({"executor": "native"})


def test_rejects_invalid_encoding_profile() -> None:
    with pytest.raises(ValidationError):
        EncodeConfig(target_video_codec="vp9")
    with pytest.raises(ValidationError):
        NativeEncodeConfig(crf=52)
