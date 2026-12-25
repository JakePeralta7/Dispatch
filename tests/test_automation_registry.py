"""Automation registry: built-in parity, catalog metadata and extensibility."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.errors import AppError
from app.schemas.automations import (
    AutomationCondition,
    AutomationConditions,
    AutomationTriggerConfig,
)
from app.services.automation_actions import ActionContext, _ActionSkipped, execute_action
from app.services.automation_registry import (
    ACTION_SPECS,
    CONDITION_SPECS,
    OPERATOR_SPECS,
    TRIGGER_SPECS,
    AutomationActionSpec,
    AutomationConditionSpec,
    AutomationOperatorSpec,
    AutomationTriggerSpec,
    freeze_automation_registries,
    register_action_spec,
    register_condition_spec,
    register_operator_spec,
    register_trigger_spec,
    temporary_action_spec,
    temporary_condition_spec,
    temporary_operator_spec,
    temporary_trigger_spec,
    thaw_automation_registries,
    unregister_action_spec,
    unregister_condition_spec,
    unregister_operator_spec,
    unregister_trigger_spec,
)
from app.services.automation_validation import (
    validate_action_target,
    validate_conditions,
    validate_trigger_config,
)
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


def test_automation_specs_are_immutable() -> None:
    specs = [
        next(iter(TRIGGER_SPECS.values())),
        next(iter(CONDITION_SPECS.values())),
        next(iter(OPERATOR_SPECS.values())),
        next(iter(ACTION_SPECS.values())),
    ]
    for spec in specs:
        with pytest.raises(FrozenInstanceError):
            cast(Any, spec).label = "changed"


def test_duplicate_trigger_condition_operator_specs() -> None:
    trigger = AutomationTriggerSpec(
        trigger="test.duplicate_trigger", label="Duplicate", hint="Duplicate trigger"
    )
    with temporary_trigger_spec(trigger):
        with pytest.raises(ValueError, match="duplicate automation trigger spec"):
            register_trigger_spec(trigger)
    assert "test.duplicate_trigger" not in TRIGGER_SPECS

    operator = AutomationOperatorSpec(op="test.duplicate_op", label="Duplicate")
    with temporary_operator_spec(operator):
        with pytest.raises(ValueError, match="duplicate automation operator spec"):
            register_operator_spec(operator)
    assert "test.duplicate_op" not in OPERATOR_SPECS

    def match(cond: Any, snapshot: Any, today: Any) -> tuple[bool, str | None]:
        return True, None

    condition = AutomationConditionSpec(
        field="test.duplicate_condition",
        label="Duplicate",
        operators=("eq",),
        match=match,
    )
    with temporary_condition_spec(condition):
        with pytest.raises(ValueError, match="duplicate automation condition spec"):
            register_condition_spec(condition)
    assert "test.duplicate_condition" not in CONDITION_SPECS


async def test_unknown_trigger_condition_operator_validation_errors() -> None:
    with pytest.raises(AppError) as trigger_error:
        validate_trigger_config("test.missing_trigger", AutomationTriggerConfig(), project_id=None)
    assert trigger_error.value.code == "invalid_automation"
    assert trigger_error.value.fields == {"trigger": ["Unsupported trigger."]}

    unknown_field = AutomationCondition.model_construct(
        field="test.missing_field", op="eq", value=1
    )
    with pytest.raises(AppError) as field_error:
        await validate_conditions(
            cast(Any, None),
            workspace_id=1,
            project_id=None,
            conditions=AutomationConditions.model_construct(match="all", items=[unknown_field]),
        )
    assert field_error.value.code == "invalid_automation"
    assert field_error.value.fields is not None
    assert "conditions.items.0.op" in field_error.value.fields

    unknown_operator = AutomationCondition.model_construct(
        field="priority", op="test.missing_op", value="high"
    )
    with pytest.raises(AppError) as operator_error:
        await validate_conditions(
            cast(Any, None),
            workspace_id=1,
            project_id=None,
            conditions=AutomationConditions.model_construct(match="all", items=[unknown_operator]),
        )
    assert operator_error.value.code == "invalid_automation"
    assert operator_error.value.fields is not None
    assert "conditions.items.0.op" in operator_error.value.fields


def test_registry_freeze_and_thaw_semantics() -> None:
    async def accept(ctx: Any) -> None:
        return None

    async def apply(ctx: Any, action: Any, index: int) -> str:
        return "ok"

    def match(cond: Any, snapshot: Any, today: Any) -> tuple[bool, str | None]:
        return True, None

    trigger = AutomationTriggerSpec(
        trigger="test.frozen_trigger", label="Frozen", hint="Frozen trigger"
    )
    condition = AutomationConditionSpec(
        field="test.frozen_condition",
        label="Frozen",
        operators=("eq",),
        match=match,
    )
    operator = AutomationOperatorSpec(op="test.frozen_op", label="Frozen")
    action = AutomationActionSpec(
        type="test.frozen_action",
        label="Frozen",
        capability="project",
        config_fields=(),
        validate=accept,
        apply=apply,
    )
    with pytest.raises(RuntimeError, match="frozen"):
        register_trigger_spec(trigger)
    with pytest.raises(RuntimeError, match="frozen"):
        register_condition_spec(condition)
    with pytest.raises(RuntimeError, match="frozen"):
        register_operator_spec(operator)
    with pytest.raises(RuntimeError, match="frozen"):
        register_action_spec(action)

    thaw_automation_registries()
    try:
        register_trigger_spec(trigger)
        register_condition_spec(condition)
        register_operator_spec(operator)
        register_action_spec(action)
        assert TRIGGER_SPECS["test.frozen_trigger"] is trigger
        assert CONDITION_SPECS["test.frozen_condition"] is condition
        assert OPERATOR_SPECS["test.frozen_op"] is operator
        assert ACTION_SPECS["test.frozen_action"] is action
    finally:
        unregister_trigger_spec(trigger.trigger)
        unregister_condition_spec(condition.field)
        unregister_operator_spec(operator.op)
        unregister_action_spec(action.type)
        freeze_automation_registries()

    assert "test.frozen_trigger" not in TRIGGER_SPECS
    assert "test.frozen_condition" not in CONDITION_SPECS
    assert "test.frozen_op" not in OPERATOR_SPECS
    assert "test.frozen_action" not in ACTION_SPECS


def test_generated_automation_ui_metadata_is_fresh() -> None:
    committed = generate_ui_metadata.AUTOMATION_TARGET.read_text(encoding="utf-8")
    assert committed == generate_ui_metadata.render_automation_metadata()
