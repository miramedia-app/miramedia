"""Validate settings overrides through the real Pydantic model graph."""

from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel, ValidationError

from miramedia.config import MiraMediaConfig
from miramedia.settings.composition import SETTINGS_SECTIONS, deep_merge
from miramedia.settings.integration_tests import HANDLERS, INTEGRATION_EFFECTIVE_PATHS
from miramedia.settings.schemas import SystemSettingsUpdate

RESTART_ONLY_OVERRIDE_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {("auth", "token_secret"), ("auth", "admin_emails")}
)

SECRET_MASK = "********"  # noqa: S105 — mask sentinel, not a credential

# New config fields named password/api_key/api_token/client_secret/smtp_password/
# shim_api_key are auto-collected as secret override paths below.
CREDENTIAL_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "password",
        "api_key",
        "api_token",
        "client_secret",
        "smtp_password",
        "shim_api_key",
    }
)

CLOUDFLARE_PROXY_PATH = ("cloudflare", "proxy")
# Credentials whose field name is not secret in other sections.
EXTRA_SECRET_OVERRIDE_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {("notifications", "pushover", "user"), CLOUDFLARE_PROXY_PATH}
)

EXCLUDED_SECRET_OVERRIDE_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {("auth", "token_secret")}
)


class SettingsValidationError(Exception):
    """Prospective settings could not be validated."""


def _format_validation_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    loc = ".".join(str(part) for part in first.get("loc", ()))
    msg = first.get("msg", "invalid value")
    return f"Invalid settings{': ' + loc if loc else ''}: {msg}"


LIST_PATH_WILDCARD = "*"


def _nested_model_type(field_annotation: Any) -> type[BaseModel] | None:  # noqa: ANN401
    from typing import Union, get_args, get_origin

    origin = get_origin(field_annotation)
    if origin in (Union, types.UnionType):
        for arg in get_args(field_annotation):
            nested = _nested_model_type(arg)
            if nested is not None:
                return nested
        return None
    if isinstance(field_annotation, type) and issubclass(field_annotation, BaseModel):
        return field_annotation
    return None


def _list_element_model_type(field_annotation: Any) -> type[BaseModel] | None:  # noqa: ANN401
    from typing import Union, get_args, get_origin

    origin = get_origin(field_annotation)
    if origin in (Union, types.UnionType):
        for arg in get_args(field_annotation):
            nested = _list_element_model_type(arg)
            if nested is not None:
                return nested
        return None
    if origin is list:
        args = get_args(field_annotation)
        if args and isinstance(args[0], type) and issubclass(args[0], BaseModel):
            return args[0]
    return None


import types  # noqa: E402 — used by _nested_model_type


def _derive_secret_override_paths() -> frozenset[tuple[str, ...]]:
    paths: set[tuple[str, ...]] = set()
    isolated = MiraMediaConfig.load_isolated()

    def walk(model: type[BaseModel], prefix: tuple[str, ...]) -> None:
        for name, field in model.model_fields.items():
            path = (*prefix, name)
            list_element = _list_element_model_type(field.annotation)
            if list_element is not None:
                walk(list_element, (*path, LIST_PATH_WILDCARD))
                continue
            nested = _nested_model_type(field.annotation)
            if nested is not None:
                walk(nested, path)
            elif (
                name in CREDENTIAL_FIELD_NAMES
                and path not in EXCLUDED_SECRET_OVERRIDE_PATHS
            ) or path in EXTRA_SECRET_OVERRIDE_PATHS:
                paths.add(path)

    for section in SETTINGS_SECTIONS:
        section_model = type(getattr(isolated, section))
        walk(section_model, (section,))

    return frozenset(paths)


SECRET_OVERRIDE_PATHS: frozenset[tuple[str, ...]] = _derive_secret_override_paths()

CONNECTION_IDENTITY_FIELDS: frozenset[str] = frozenset(
    {
        "host",
        "port",
        "smtp_host",
        "smtp_port",
        "url",
        "base_path",
        "path",
        "https_enabled",
        "configuration_endpoint",
    }
)
# Keys that other apps send to MiraMedia. MiraMedia never sends them to a target.
_INCOMING_CREDENTIAL_PATHS = frozenset({("subtitles", "bazarr", "shim_api_key")})
# Options that protect a credential in transit, with their safe value.
TRANSPORT_SAFE_VALUES: dict[str, bool] = {
    "use_tls": True,
    "verify_tls": True,
    "allow_self_signed": False,
}


def _bool_expected(annotation: Any) -> bool:  # noqa: ANN401
    from typing import Union, get_args, get_origin

    if annotation is bool:
        return True
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        return any(_bool_expected(arg) for arg in get_args(annotation))
    return False


def _validate_override_value_types(
    overrides: dict,
    model: type[BaseModel],
    path: tuple[str, ...],
) -> None:
    for key, value in overrides.items():
        if key not in model.model_fields:
            continue
        field = model.model_fields[key]
        field_path = (*path, key)
        if isinstance(value, dict):
            nested = _nested_model_type(field.annotation)
            if nested is not None:
                _validate_override_value_types(value, nested, field_path)
            continue
        if _bool_expected(field.annotation) and isinstance(value, str):
            msg = f"Invalid boolean setting: {'.'.join(field_path)}"
            raise SettingsValidationError(msg)


def _reject_unknown_override_keys(
    overrides: dict,
    model: type[BaseModel],
    path: tuple[str, ...],
) -> None:
    if not isinstance(overrides, dict):
        msg = f"Invalid settings section {'.'.join(path)}: expected object"
        raise SettingsValidationError(msg)
    for key, value in overrides.items():
        if key not in model.model_fields:
            msg = f"Unknown setting: {'.'.join((*path, key))}"
            raise SettingsValidationError(msg)
        if isinstance(value, dict):
            nested = _nested_model_type(model.model_fields[key].annotation)
            if nested is not None:
                _reject_unknown_override_keys(value, nested, (*path, key))


def _iter_secret_leaf_targets(
    root: Any,  # noqa: ANN401
    path: tuple[str, ...],
) -> list[tuple[dict[str, Any], str]]:
    targets: list[tuple[dict[str, Any], str]] = []

    def walk(node: Any, remaining: tuple[str, ...]) -> None:  # noqa: ANN401
        if not remaining:
            return
        if len(remaining) == 1:
            key = remaining[0]
            if key != LIST_PATH_WILDCARD and isinstance(node, dict) and key in node:
                targets.append((node, key))
            return
        head, tail = remaining[0], remaining[1:]
        if head == LIST_PATH_WILDCARD:
            if isinstance(node, list):
                for item in node:
                    walk(item, tail)
            return
        if isinstance(node, dict) and head in node:
            walk(node[head], tail)

    walk(root, path)
    return targets


def _holds_credential(path: tuple[str, ...], value: Any) -> bool:  # noqa: ANN401
    if not isinstance(value, str) or not value:
        return False
    # A proxy address is secret only with a user part.
    return path != CLOUDFLARE_PROXY_PATH or "@" in value


def mask_secret_values(tree: dict) -> dict:
    """Deep-copy *tree* and replace stored credential leaves with ``SECRET_MASK``."""
    result = copy.deepcopy(tree)
    for path in SECRET_OVERRIDE_PATHS:
        for parent, key in _iter_secret_leaf_targets(result, path):
            if _holds_credential(path, parent[key]):
                parent[key] = SECRET_MASK
    return result


def _connection_target(model: type[BaseModel], section: dict) -> dict[str, Any]:
    """Return the target that the connection test uses for *section*."""
    fields = (CONNECTION_IDENTITY_FIELDS | TRANSPORT_SAFE_VALUES.keys()) & (
        model.model_fields.keys()
    )
    target = model.model_validate({k: section[k] for k in fields if k in section})
    return target.model_dump(include=set(fields))


def masked_credential_with_changed_target(
    config: dict,
    effective_section: dict,
    section_path: tuple[str, ...],
) -> bool:
    """True when a masked credential would go to another or less protected target."""
    model = next(
        HANDLERS[name][0]
        for name, path in INTEGRATION_EFFECTIVE_PATHS.items()
        if path == section_path
    )
    # Only a credential that the test sends can reach another target.
    credential_keys = {
        path[-1]
        for path in SECRET_OVERRIDE_PATHS
        if path[:-1] == section_path and path[-1] in model.model_fields
    }
    has_masked_credential = any(
        config.get(key) == SECRET_MASK for key in credential_keys if key in config
    )
    if not has_masked_credential:
        return False
    # Compare parsed targets, because the test fills an omitted field with a default.
    try:
        requested = _connection_target(model, config)
    except ValidationError:
        return False  # The test refuses this config before it connects.
    try:
        stored = _connection_target(model, effective_section)
    except ValidationError:
        return True
    if any(
        requested[field] != stored[field]
        for field in CONNECTION_IDENTITY_FIELDS & stored.keys()
    ):
        return True
    # A check that the settings do not store counts as on.
    return any(
        effective_section.get(field, safe) is safe
        and requested.get(field, config.get(field, safe)) is not safe
        for field, safe in TRANSPORT_SAFE_VALUES.items()
    )


def _target_changed(before: dict, after: dict) -> bool:
    """True when *after* names another target or drops a check of the connection."""
    return any(
        before.get(field) != after.get(field) for field in CONNECTION_IDENTITY_FIELDS
    ) or any(
        before.get(field) is safe and after.get(field) is not safe
        for field, safe in TRANSPORT_SAFE_VALUES.items()
    )


def credentials_with_new_target(
    before: dict, after: dict, supplied: dict
) -> list[tuple[str, ...]]:
    """Return stored credentials that a change would send to another target.

    *before* and *after* are effective settings. A credential in *supplied* is a
    new entry by the administrator, so it can go to the new target.
    """
    result: list[tuple[str, ...]] = []
    for path in sorted(SECRET_OVERRIDE_PATHS - _INCOMING_CREDENTIAL_PATHS):
        if LIST_PATH_WILDCARD in path:
            continue  # List items get a stored credential only for the same address.
        value = _get_path(before, path)
        if (
            _holds_credential(path, value)
            and _get_path(after, path) == value
            and _get_path(supplied, path) is None
            and _target_changed(
                _get_path(before, path[:-1]) or {}, _get_path(after, path[:-1]) or {}
            )
        ):
            result.append(path)
    return result


def _stored_list_item(stored: list, item: dict, index: int) -> dict | None:
    """Return the stored item with the address of *item*, first at the same index."""
    same_index = stored[index : index + 1]
    for candidate in (*same_index, *stored):
        if isinstance(candidate, dict) and candidate.get("url") == item.get("url"):
            return candidate
    return None


def resolve_masked_config(
    config: dict,
    effective_section: dict,
    section_path: tuple[str, ...] | None = None,
) -> dict:
    """Replace mask sentinels in *config* with stored values from *effective_section*.

    Only credential leaves listed in ``SECRET_OVERRIDE_PATHS`` under *section_path*
    are substituted; other sentinels are left unchanged.
    """
    result = copy.deepcopy(config)
    prefix = section_path or ()

    def _resolve(
        node: dict[str, Any],
        effective: dict[str, Any],
        path_prefix: tuple[str, ...],
    ) -> None:
        for key, value in list(node.items()):
            full_path = (*path_prefix, key)
            if value == SECRET_MASK:
                if full_path in SECRET_OVERRIDE_PATHS:
                    stored = effective.get(key, "")
                    node[key] = stored if isinstance(stored, str) else ""
            elif isinstance(value, dict):
                nested = effective.get(key)
                if isinstance(nested, dict):
                    _resolve(value, nested, full_path)
            elif isinstance(value, list):
                effective_list = effective.get(key)
                if isinstance(effective_list, list):
                    for index, item in enumerate(value):
                        if not isinstance(item, dict):
                            continue
                        effective_item = (
                            effective_list[index]
                            if index < len(effective_list)
                            and isinstance(effective_list[index], dict)
                            else {}
                        )
                        _resolve(item, effective_item, full_path)

    if isinstance(result, dict) and isinstance(effective_section, dict):
        _resolve(result, effective_section, prefix)
    return result


def _restore_masked_list_secrets(
    existing: dict,
    patch: dict,
    path: tuple[str, ...],
) -> None:
    """Restore stored list-item secrets when *patch* still carries the mask sentinel."""
    if LIST_PATH_WILDCARD not in path:
        return
    wildcard_index = path.index(LIST_PATH_WILDCARD)
    prefix = path[:wildcard_index]
    suffix = path[wildcard_index + 1 :]
    if not suffix or suffix[0] == LIST_PATH_WILDCARD:
        return

    existing_node: Any = existing
    patch_node: Any = patch
    for key in prefix:
        if not isinstance(existing_node, dict) or not isinstance(patch_node, dict):
            return
        existing_node = existing_node.get(key)
        if key not in patch_node:
            return
        patch_node = patch_node[key]

    if not isinstance(existing_node, list) or not isinstance(patch_node, list):
        return

    # A stored secret goes back only to the item with the same address.
    leaf_key = suffix[-1]
    for index, patch_item in enumerate(patch_node):
        if not isinstance(patch_item, dict):
            continue
        if patch_item.get(leaf_key) != SECRET_MASK:
            continue
        existing_item = _stored_list_item(existing_node, patch_item, index)
        if existing_item is None:
            continue
        stored = existing_item.get(leaf_key)
        if isinstance(stored, str) and stored:
            patch_item[leaf_key] = copy.deepcopy(stored)


def strip_masked_values(patch: dict, *, existing: dict | None = None) -> dict:
    """Remove credential leaves set to the mask sentinel (unchanged on write)."""
    result = copy.deepcopy(patch)
    if existing is not None:
        for path in SECRET_OVERRIDE_PATHS:
            if LIST_PATH_WILDCARD in path:
                _restore_masked_list_secrets(existing, result, path)
    for path in SECRET_OVERRIDE_PATHS:
        if LIST_PATH_WILDCARD in path:
            for parent, key in _iter_secret_leaf_targets(result, path):
                if parent.get(key) == SECRET_MASK:
                    del parent[key]
            continue
        node: Any = result
        stack: list[tuple[dict[str, Any], str]] = []
        for key in path[:-1]:
            if not isinstance(node, dict) or key not in node:
                break
            stack.append((node, key))
            node = node[key]
        else:
            if isinstance(node, dict) and path[-1] in node:
                if node[path[-1]] == SECRET_MASK:
                    del node[path[-1]]
                    for parent, key in reversed(stack):
                        child = parent[key]
                        if isinstance(child, dict) and not child:
                            del parent[key]
                        else:
                            break
    return result


def strip_restart_only_overrides(overrides: dict) -> dict:
    result = copy.deepcopy(overrides)
    for path in RESTART_ONLY_OVERRIDE_PATHS:
        _delete_path(result, path)
    return result


def _delete_path(root: dict, path: tuple[str, ...]) -> None:
    for parent, key in _iter_secret_leaf_targets(root, path):
        if key in parent:
            del parent[key]
    if LIST_PATH_WILDCARD in path:
        return
    node: Any = root
    stack: list[tuple[dict, str]] = []
    for key in path[:-1]:
        if not isinstance(node, dict) or key not in node:
            return
        stack.append((node, key))
        node = node[key]
    for parent, key in reversed(stack):
        if isinstance(parent[key], dict) and not parent[key]:
            del parent[key]
        else:
            break


def _get_path(root: dict, path: tuple[str, ...]) -> Any:  # noqa: ANN401
    node: Any = root
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _set_path(root: dict, path: tuple[str, ...], value: Any) -> None:  # noqa: ANN401
    node: Any = root
    for key in path[:-1]:
        if not isinstance(node.get(key), dict):
            node[key] = {}
        node = node[key]
    node[path[-1]] = copy.deepcopy(value)


def clear_paths(overrides: dict, paths: list[tuple[str, ...]]) -> dict:
    """Return *overrides* with an empty text at each path."""
    result = copy.deepcopy(overrides)
    for path in paths:
        _set_path(result, path, "")
    return result


def _carry_forward_list_secrets(
    existing: dict,
    merged: dict,
    path: tuple[str, ...],
) -> None:
    if LIST_PATH_WILDCARD not in path:
        return
    wildcard_index = path.index(LIST_PATH_WILDCARD)
    prefix = path[:wildcard_index]
    suffix = path[wildcard_index + 1 :]
    if not suffix or suffix[0] == LIST_PATH_WILDCARD:
        return

    existing_node: Any = existing
    merged_node: Any = merged
    for key in prefix:
        if not isinstance(existing_node, dict) or not isinstance(merged_node, dict):
            return
        existing_node = existing_node.get(key)
        if key not in merged_node:
            return
        merged_node = merged_node[key]

    if not isinstance(existing_node, list) or not isinstance(merged_node, list):
        return

    # A stored secret goes back only to the item with the same address.
    leaf_key = suffix[-1]
    for index, merged_item in enumerate(merged_node):
        if not isinstance(merged_item, dict):
            continue
        if merged_item.get(leaf_key):
            continue
        existing_item = _stored_list_item(existing_node, merged_item, index)
        if existing_item is None:
            continue
        stored = existing_item.get(leaf_key)
        if stored:
            merged_item[leaf_key] = copy.deepcopy(stored)


def carry_forward_secrets(existing: dict, merged: dict) -> dict:
    """Copy stored secret overrides into *merged* when absent from an import."""
    result = copy.deepcopy(merged)
    for path in SECRET_OVERRIDE_PATHS:
        if LIST_PATH_WILDCARD in path:
            _carry_forward_list_secrets(existing, result, path)
            continue
        existing_value = _get_path(existing, path)
        if not _holds_credential(path, existing_value):
            continue
        if _get_path(result, path) is None:
            _set_path(result, path, existing_value)
    return result


def reject_restart_only_incoming(overrides: dict) -> None:
    for path in RESTART_ONLY_OVERRIDE_PATHS:
        node: Any = overrides
        for key in path:
            if not isinstance(node, dict) or key not in node:
                break
            node = node[key]
        else:
            msg = f"Setting {'.'.join(path)} cannot be changed at runtime"
            raise SettingsValidationError(msg)


def reject_restart_only_clear_path(path: list[str]) -> None:
    if tuple(path) in RESTART_ONLY_OVERRIDE_PATHS:
        dotted = ".".join(path)
        msg = f"Setting {dotted} cannot be changed at runtime"
        raise SettingsValidationError(msg)


def validate_incoming_settings_update(data: dict) -> dict:
    model = SystemSettingsUpdate.model_validate(data)
    return model.model_dump(mode="json", exclude_unset=True)


def preserve_live_token_secret(config: MiraMediaConfig) -> MiraMediaConfig:
    live_secret = MiraMediaConfig().auth.token_secret
    config.auth = config.auth.model_copy(update={"token_secret": live_secret})
    return config


def build_merged_validated_config(overrides: dict | None = None) -> MiraMediaConfig:
    """Deep-merge overrides into an isolated TOML baseline and validate strictly."""
    baseline = MiraMediaConfig.load_isolated()
    if not overrides:
        return preserve_live_token_secret(baseline)

    from miramedia.settings.normalize import migrate_playback_overrides

    sanitized = strip_restart_only_overrides(migrate_playback_overrides(overrides))
    isolated = MiraMediaConfig.load_isolated()
    for section in SETTINGS_SECTIONS:
        section_model_type = type(getattr(isolated, section))
        base_dict = getattr(baseline, section).model_dump(mode="json")
        if section in sanitized:
            _reject_unknown_override_keys(
                sanitized[section], section_model_type, (section,)
            )
            _validate_override_value_types(
                sanitized[section], section_model_type, (section,)
            )
            merged = deep_merge(base_dict, sanitized[section])
        else:
            merged = base_dict
        try:
            validated = section_model_type.model_validate(merged, strict=True)
        except ValidationError as exc:
            raise SettingsValidationError(_format_validation_error(exc)) from exc
        setattr(isolated, section, validated)
    return preserve_live_token_secret(isolated)


def sanitize_persisted_overrides(overrides: dict) -> dict:
    reject_restart_only_incoming(overrides)
    sanitized = strip_restart_only_overrides(overrides)
    build_merged_validated_config(sanitized)
    return sanitized


def sanitize_export_overrides(overrides: dict) -> dict:
    result = strip_restart_only_overrides(overrides)
    for path in SECRET_OVERRIDE_PATHS:
        if path == CLOUDFLARE_PROXY_PATH and not _holds_credential(
            path, _get_path(result, path)
        ):
            continue
        _delete_path(result, path)
    return result
