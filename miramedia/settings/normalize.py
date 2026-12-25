"""Pure transforms for stored settings overrides (no DB side effects)."""

from __future__ import annotations

import copy
from typing import Any


def _convert_scoring_rule_list(legacy: list) -> list[dict[str, Any]]:
    return [
        {
            "name": r.get("name", ""),
            "keywords": r.get("keywords", []),
            "score_modifier": int(r.get("score_modifier", 0) or 0),
            "enabled": r.get("enabled", True),
        }
        for r in legacy
        if r.get("name")
    ]


def migrate_native_metadata_enabled(data: dict) -> dict:
    """Legacy ``metadata.native.enabled`` → split into tvmaze + cinemeta flags."""
    result = copy.deepcopy(data)
    if "enabled" in result:
        legacy = result.pop("enabled")
        if legacy is not None:
            result.setdefault("tvmaze", {}).setdefault("enabled", legacy)
            result.setdefault("cinemeta", {}).setdefault("enabled", legacy)
    return result


def migrate_playback_overrides(overrides: dict) -> dict:
    """Legacy ``watchlists.continue_watching`` → ``playback.continue_watching``.

    Existing ``playback`` values win over migrated legacy ones.
    """
    result = copy.deepcopy(overrides)
    watchlists = result.get("watchlists")
    if not isinstance(watchlists, dict) or "continue_watching" not in watchlists:
        return result
    legacy = watchlists.pop("continue_watching")
    if legacy is not None:
        result.setdefault("playback", {}).setdefault("continue_watching", legacy)
    if not watchlists:
        result.pop("watchlists")
    return result


def migrate_requests_section(data: dict) -> dict:
    """Strip removed fields and map legacy master ``enabled`` → ``native.enabled``."""
    result = copy.deepcopy(data)
    result.pop("auto_approve_superuser", None)
    if "enabled" in result:
        legacy_master = result.pop("enabled")
        if legacy_master:
            native = result.setdefault("native", {})
            if isinstance(native, dict):
                native.setdefault("enabled", True)
    return result


def migrate_subtitles_section(data: dict) -> dict:
    """Legacy ``subtitles.enabled = false`` → disable native + bazarr backends."""
    result = copy.deepcopy(data)
    if "enabled" in result:
        legacy_master = result.pop("enabled")
        if legacy_master is False:
            native = result.get("native") or {}
            if isinstance(native, dict):
                native.setdefault("enabled", False)
                result["native"] = native
            bazarr = result.get("bazarr") or {}
            if isinstance(bazarr, dict):
                bazarr.setdefault("enabled", False)
                result["bazarr"] = bazarr
    return result


def drop_removed_native_indexer_keys(data: object) -> object:
    """Drop the site lists that moved to the site table and had no effect here."""
    if not isinstance(data, dict):
        return data
    removed = ("disabled_sites", "custom_torznab_sites")
    return {key: value for key, value in data.items() if key not in removed}


def migrate_indexer_scoring_rules(data: dict) -> dict:
    """Map legacy scoring-rule lists onto ``quality_options`` / ``codec_options``."""
    result = copy.deepcopy(data)
    if "quality_scoring_rules" in result:
        legacy_quality = result.pop("quality_scoring_rules")
        if "quality_options" not in result:
            result["quality_options"] = _convert_scoring_rule_list(legacy_quality or [])
    if "codec_scoring_rules" in result:
        legacy_codec = result.pop("codec_scoring_rules")
        if "codec_options" not in result:
            result["codec_options"] = _convert_scoring_rule_list(legacy_codec or [])
    return result


def _move_cloudflare_section(config: dict, native: dict) -> None:
    legacy: dict = {}
    for key in ("cloudflare_solver", "cloudflare_bypass"):
        moved = native.pop(key, None)
        if isinstance(moved, dict):
            legacy |= moved
    legacy.pop("enabled", None)
    if legacy:
        config["cloudflare"] = {**legacy, **(config.get("cloudflare") or {})}


def _share_indexer_timeout(indexers: dict) -> None:
    promoted: int | None = None
    for name in ("prowlarr", "jackett", "native"):
        node = indexers.get(name)
        if isinstance(node, dict) and "timeout_seconds" in node:
            value = node.pop("timeout_seconds")
            if promoted is None:
                promoted = value
    if promoted is not None:
        indexers.setdefault("timeout_seconds", promoted)


def migrate_legacy_keys(config: dict) -> dict:
    """Return a copy with each moved or removed key in its present place.

    The configuration file and the stored overrides can both hold old keys.
    """
    result = copy.deepcopy(config)

    indexers = result.get("indexers")
    if isinstance(indexers, dict):
        native = indexers.get("native")
        if isinstance(native, dict):
            _move_cloudflare_section(result, native)
        indexers = result["indexers"] = migrate_indexer_scoring_rules(indexers)
        _share_indexer_timeout(indexers)

    metadata = result.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("native"), dict):
        metadata["native"] = migrate_native_metadata_enabled(metadata["native"])

    torrents = result.get("torrents")
    if isinstance(torrents, dict) and isinstance(torrents.get("native"), dict):
        torrents["native"].pop("download_path", None)

    if isinstance(result.get("notifications"), dict):
        result["notifications"].pop("enabled", None)

    if isinstance(result.get("requests"), dict):
        result["requests"] = migrate_requests_section(result["requests"])

    if isinstance(result.get("subtitles"), dict):
        result["subtitles"] = migrate_subtitles_section(result["subtitles"])

    return migrate_playback_overrides(result)


def _score_options_by_order(options: object) -> None:
    """Old stored options had no score; their order in the list was the rank."""
    if not isinstance(options, list):
        return
    rows = [row for row in options if isinstance(row, dict)]
    if all("score_modifier" in row for row in rows):
        return
    rank = sum(1 for row in rows if row.get("enabled", True))
    for row in rows:
        if "score_modifier" in row:
            continue
        if row.get("enabled", True):
            row["score_modifier"] = rank * 100
            rank -= 1
        else:
            row["score_modifier"] = 0


def normalize_legacy_overrides(overrides: dict) -> dict:
    """Deep-copy read transform for legacy key migrations (no persistence)."""
    result = migrate_legacy_keys(overrides or {})
    indexers = result.get("indexers")
    if isinstance(indexers, dict):
        for key in ("quality_options", "codec_options"):
            _score_options_by_order(indexers.get(key))
    return result


def normalize_stored_overrides(overrides: dict | None) -> dict:
    """Normalize legacy keys and strip restart-only fields for effective reads."""
    from miramedia.settings.validation import strip_restart_only_overrides

    return strip_restart_only_overrides(normalize_legacy_overrides(overrides or {}))
