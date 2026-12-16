import asyncio

import pytest

from miramedia.config import MiraMediaConfig


@pytest.mark.parametrize("enabled", [False, True])
def test_encoding_feature_tracks_active_backend(monkeypatch, enabled):
    from miramedia.core import router

    config = MiraMediaConfig.load_isolated()
    config.encode.native.enabled = enabled
    monkeypatch.setattr(router, "config", config)

    assert asyncio.run(router.get_features()).encodes is enabled
