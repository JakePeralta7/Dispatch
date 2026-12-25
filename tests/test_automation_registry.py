"""Automation registry: built-in parity, catalog metadata and extensibility."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.errors import AppError
from app.services.automation_actions import ActionContext, _ActionSkipped, execute_action
from app.services.automation_registry import (
    ACTION_SPECS,
    CONDITION_SPECS,
    OPERATOR_SPECS,
    TRIGGER_SPECS,
    AutomationActionSpec,
    register_action_spec,
    temporary_action_spec,
)
from app.services.automation_validation import validate_action_target
from app.services.automations import automation_catalog
from app.vocabularies import (
    AUTOMATION_ACTION_TYPES,
    AUTOMATION_CONDITION_FIELDS,
    AUTOMATION_OPERATORS,
    AUTOMATION_TRIGGERS,
)
from tools import generate_ui_metadata


def test_builtin_specs_match_api_vocabularies() -> None:
    assert tuple(TRIGGER_SPECS) == AUTOMATION_TRIGGERS
    assert tuple(CONDITION_SPECS) == AUTOMATION_CONDITION_FIELDS
    assert tuple(OPERATOR_SPECS) == AUTOMATION_OPERATORS
    assert tuple(ACTION_SPECS) == AUTOMATION_ACTION_TYPES
    for trigger_spec in TRIGGER_SPECS.values():
        assert trigger_spec.label and trigger_spec.hint
    for condition_spec in CONDITION_SPECS.values():
        assert condition_spec.label
    for operator_spec in OPERATOR_SPECS.values():
        assert operator_spec.label
    for action_spec in ACTION_SPECS.values():
        assert action_spec.label
        assert action_spec.needs_task == (action_spec.capability == "task")
    assert {
        action_spec.type for action_spec in ACTION_SPECS.values() if not action_spec.needs_task
    } == {
        "create_task",
        "call_webhook",
    }


def test_catalog_projects_lists_and_specs_from_the_registry() -> None:
    catalog = automation_catalog()
    assert catalog.triggers == [spec.trigger for spec in TRIGGER_SPECS.values()]
    assert catalog.condition_fields == [spec.field for spec in CONDITION_SPECS.values()]
    assert catalog.operators == [spec.op for spec in OPERATOR_SPECS.values()]
    assert catalog.action_types == [spec.type for spec in ACTION_SPECS.values()]
    assert [item.trigger for item in catalog.trigger_specs] == catalog.triggers
    assert [item.field for item in catalog.condition_specs] == catalog.condition_fields
    assert [item.op for item in catalog.operator_specs] == catalog.operators
    assert [item.type for item in catalog.action_specs] == catalog.action_types
    assert {item.type: item.needs_task for item in catalog.action_specs} == {
        key: spec.needs_task for key, spec in ACTION_SPECS.items()
    }
    assert catalog.action_specs[0].label == ACTION_SPECS[catalog.action_specs[0].type].label


async def test_fake_action_spec_dispatches_validation_and_apply() -> None:
    calls: list[tuple[str, str]] = []

    async def validate(ctx: Any) -> None:
        calls.append(("validate", ctx.field_path))

    async def apply(ctx: Any, action: Any, index: int) -> str:
        calls.append(("apply", action.type))
        return f"fake-{index}"

    spec = AutomationActionSpec(
        type="test.fake_action",
        label="Fake action",
        capability="project",
        config_fields=("value",),
        validate=validate,
        apply=apply,
    )
    action = cast(Any, SimpleNamespace(type="test.fake_action", value=1))
    with temporary_action_spec(spec):
        await validate_action_target(
            cast(Any, None),
            workspace_id=1,
            project_id=None,
            action=action,
            field_path="actions.0",
        )
        ctx = ActionContext(
            db=cast(Any, None),
            rule=cast(Any, None),
            run=cast(Any, None),
            task=None,
            project=None,
            actor=None,
        )
        assert await execute_action(ctx, action, 0) == "fake-0"
    assert calls == [("validate", "actions.0"), ("apply", "test.fake_action")]
    assert "test.fake_action" not in ACTION_SPECS


async def test_duplicate_and_unknown_action_specs() -> None:
    async def accept(ctx: Any) -> None:
        return None

    async def apply(ctx: Any, action: Any, index: int) -> str:
        return "ok"

    spec = AutomationActionSpec(
        type="test.duplicate_action",
        label="Duplicate",
        capability="project",
        config_fields=(),
        validate=accept,
        apply=apply,
    )
    with temporary_action_spec(spec):
        with pytest.raises(ValueError, match="duplicate automation action spec"):
            register_action_spec(spec)

    unknown = cast(Any, SimpleNamespace(type="test.missing_action"))
    with pytest.raises(AppError) as invalid:
        await validate_action_target(
            cast(Any, None),
            workspace_id=1,
            project_id=None,
            action=unknown,
            field_path="actions.0",
        )
    assert invalid.value.code == "invalid_automation"
    assert invalid.value.fields is not None
    assert "actions.0" in invalid.value.fields

    ctx = ActionContext(
        db=cast(Any, None),
        rule=cast(Any, None),
        run=cast(Any, None),
        task=cast(Any, object()),
        project=None,
        actor=None,
    )
    with pytest.raises(_ActionSkipped, match="Unsupported action"):
        await execute_action(ctx, unknown, 0)


def test_generated_automation_ui_metadata_is_fresh() -> None:
    committed = generate_ui_metadata.AUTOMATION_TARGET.read_text(encoding="utf-8")
    assert committed == generate_ui_metadata.render_automation_metadata()
