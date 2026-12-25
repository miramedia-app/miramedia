# ruff: noqa: RUF012 -- pydantic copies mutable defaults; ruff cannot see the base class.
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import model_validator

from miramedia.settings_base import AtLeastOne, NotNegative, SettingsSection


class JellyfinViewingSyncConfig(SettingsSection):
    # Emby has nearly the same API, so it uses the same section.
    server: Literal["jellyfin", "emby"] = "jellyfin"
    url: str = ""
    api_key: str = ""
    allow_private_network: bool = True
    allow_insecure_transport: bool = True
    timeout_seconds: AtLeastOne = 30
    # A message with this secret starts a run at once. Empty: no message is accepted.
    webhook_secret: str = ""
    # Jellyfin user GUID -> MiraMedia user.id (UUID string).
    user_map: dict[str, str] = {}


class TraktViewingSyncConfig(SettingsSection):
    # The ID of an own Trakt application. Users then connect their accounts.
    client_id: str = ""


class ViewingSyncConfig(SettingsSection):
    """Read viewing state from an external server. By default, nothing is applied."""

    enabled: bool = False
    poll_interval_minutes: AtLeastOne = 60
    # Write the external state into MiraMedia. Without these, a run stores proposals only.
    apply_progress: bool = False
    apply_watched: bool = False
    # Write the plays of MiraMedia into Jellyfin or Emby.
    push_plays: bool = False
    retention_days: NotNegative = 14
    retention_min_rows: NotNegative = 5000
    jellyfin: JellyfinViewingSyncConfig = JellyfinViewingSyncConfig()
    trakt: TraktViewingSyncConfig = TraktViewingSyncConfig()

    @staticmethod
    def validate_user_map(user_map: dict[str, str]) -> dict[str, UUID]:
        """Return jellyfin_user_id -> miramedia user UUID; abort on duplicate targets."""
        mapped: dict[str, UUID] = {}
        seen_targets: dict[UUID, str] = {}
        for jellyfin_id, miramedia_id in user_map.items():
            jellyfin_key = jellyfin_id.strip()
            # The settings page keeps a removed user with an empty value, because a
            # save merges maps and cannot delete a key.
            if not jellyfin_key or not str(miramedia_id).strip():
                continue
            try:
                target = UUID(str(miramedia_id).strip())
            except ValueError as exc:
                msg = (
                    f"invalid MiraMedia user id in jellyfin user_map: {miramedia_id!r}"
                )
                raise ValueError(msg) from exc
            if target in seen_targets:
                msg = (
                    "duplicate MiraMedia user in jellyfin user_map: "
                    f"{target} mapped from {seen_targets[target]!r} and {jellyfin_key!r}"
                )
                raise ValueError(msg)
            seen_targets[target] = jellyfin_key
            mapped[jellyfin_key] = target
        return mapped

    @model_validator(mode="after")
    def _check_user_map_when_enabled(self) -> ViewingSyncConfig:
        if self.enabled and self.jellyfin.user_map:
            self.validate_user_map(self.jellyfin.user_map)
        return self
