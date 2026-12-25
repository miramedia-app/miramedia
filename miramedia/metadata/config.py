# ruff: noqa: RUF012 -- pydantic copies mutable defaults; ruff cannot see the base class.
from pydantic import model_validator

from miramedia.settings_base import AtLeastOne, SettingsSection


class TvmazeConfig(SettingsSection):
    enabled: bool = True


class CinemetaConfig(SettingsSection):
    enabled: bool = True


class NativeMetadataConfig(SettingsSection):
    tvmaze: TvmazeConfig = TvmazeConfig()
    cinemeta: CinemetaConfig = CinemetaConfig()

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_enabled(cls, data: object) -> object:
        """Legacy TOML/init: `[metadata.native] enabled = X` → split into tvmaze + cinemeta."""
        if not isinstance(data, dict):
            return data
        if "enabled" in data:
            legacy = data.pop("enabled")
            if legacy is not None:
                data.setdefault("tvmaze", {}).setdefault("enabled", legacy)
                data.setdefault("cinemeta", {}).setdefault("enabled", legacy)
        return data

    @property
    def enabled(self) -> bool:
        return self.tvmaze.enabled or self.cinemeta.enabled


class TmdbConfig(SettingsSection):
    enabled: bool = False
    api_key: str = ""
    primary_languages: list[str] = []  # ISO 639-1 language codes
    default_language: str = "en"  # ISO 639-1 language codes


class TvdbConfig(SettingsSection):
    enabled: bool = False
    api_key: str = ""


class MetadataProviderConfig(SettingsSection):
    @model_validator(mode="before")
    @classmethod
    def _drop_removed_keys(cls, data: object) -> object:
        # ``desired_languages`` never had an effect. Old files can still have it.
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k != "desired_languages"}
        return data

    check_interval_hours: AtLeastOne = 168
    # Transient provider/DNS failures are stamped and skipped for this long so
    # the scheduler does not hammer the same unreachable endpoint in a tight loop.
    failure_backoff_hours: AtLeastOne = 6
    native: NativeMetadataConfig = NativeMetadataConfig()
    tmdb: TmdbConfig = TmdbConfig()
    tvdb: TvdbConfig = TvdbConfig()
