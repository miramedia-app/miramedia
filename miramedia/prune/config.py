from typing import Literal

from pydantic import Field, model_validator

from miramedia.settings_base import SettingsSection


class PruneConfig(SettingsSection):
    enabled: bool = False
    apply: bool = False
    include_movies: bool = True
    include_episodes: bool = True
    watched_days: int = Field(default=0, ge=0)
    play_count: int = Field(default=0, ge=0)
    added_days: int = Field(default=0, ge=0)
    released_days: int = Field(default=0, ge=0)
    watched_by: Literal["any", "all"] = "all"
    grace_days: int = Field(default=7, ge=0)
    expiry_enabled: bool = False
    space_enabled: bool = False
    min_free_gb: float = Field(default=0, ge=0)
    target_free_gb: float = Field(default=0, ge=0)
    max_deletes_per_run: int = Field(default=50, ge=1)
    # Days in the recycle bin. 0 deletes the files at once.
    recycle_days: int = Field(default=0, ge=0, le=365)
    # Delete a file this many days after a better file replaced it. 0 is off.
    # Works also when ``enabled`` is off.
    replaced_after_days: int = Field(default=0, ge=0, le=365)
    keep_latest_episode: bool = True
    protect_watchlisted: bool = True
    notify: bool = True

    @model_validator(mode="after")
    def validate_policy(self) -> "PruneConfig":
        if self.apply and not self.enabled:
            msg = "apply requires enabled"
            raise ValueError(msg)
        if self.apply and not (self.expiry_enabled or self.space_enabled):
            msg = "apply requires an expiry or space trigger"
            raise ValueError(msg)
        if self.apply and not any(
            (self.watched_days, self.play_count, self.added_days, self.released_days)
        ):
            msg = "apply requires at least one eligibility criterion"
            raise ValueError(msg)
        if self.space_enabled and not (
            self.min_free_gb > 0 and self.target_free_gb >= self.min_free_gb
        ):
            msg = "space pruning requires target_free_gb >= min_free_gb > 0"
            raise ValueError(msg)
        return self
