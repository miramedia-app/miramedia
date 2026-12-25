from typing import Annotated

from pydantic import Field

from miramedia.settings_base import NotNegative, SettingsSection, limited


class StreamsConfig(SettingsSection):
    enabled: bool = True  # Master switch for in-app playback/streaming
    downloads: bool = True  # Allow downloading media files from the player
    hls_cache_max_gb: Annotated[float, limited(0)] = 20.0
    hls_cache_max_age_days: NotNegative = 30
    max_transcodes: int = Field(default=2, ge=0)  # 0 = no limit
