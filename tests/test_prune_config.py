import pytest
from pydantic import ValidationError

from miramedia.prune.config import PruneConfig
from miramedia.settings.schemas import PruneSettingsSchema


def test_apply_requires_both_safety_gates_policy_and_criteria() -> None:
    with pytest.raises(ValidationError):
        PruneConfig(enabled=False, apply=True, watched_days=30, expiry_enabled=True)
    with pytest.raises(ValidationError):
        PruneConfig(enabled=True, apply=True, expiry_enabled=True)
    with pytest.raises(ValidationError):
        PruneConfig(enabled=True, apply=True, watched_days=30)
    assert PruneConfig(
        enabled=True, apply=True, watched_days=30, expiry_enabled=True
    ).apply


def test_patch_schema_checks_limits_and_complete_cross_field_values() -> None:
    with pytest.raises(ValidationError):
        PruneSettingsSchema(watched_days=-1)
    with pytest.raises(ValidationError):
        PruneSettingsSchema(max_deletes_per_run=0)
    with pytest.raises(ValidationError):
        PruneSettingsSchema(
            apply=True,
            enabled=True,
            expiry_enabled=False,
            space_enabled=False,
            watched_days=0,
            play_count=0,
            added_days=0,
            released_days=0,
        )
    PruneSettingsSchema(apply=True)
