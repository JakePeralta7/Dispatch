"""Structured first-party registries for automation rules.

Modelled on the scheduler's ``JOB_HANDLERS``/``DEAD_LETTER_HOOKS`` tables:
one immutable spec per trigger, condition field, operator and action carries
its display metadata plus its validation/match/apply handlers. Validation,
catalog projection and execution resolve specs by key instead of keeping
parallel ``if/elif`` chains. Registrations reject duplicates; tests can add a
throwaway spec through the ``temporary_*`` helpers without editing core code.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from app.schemas.automations import (
    AutomationAction,
    AutomationCondition,
    AutomationTriggerConfig,
)
from app.services.automation_actions import ActionContext
from app.services.automation_conditions import TaskSnapshot

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class TriggerValidationContext:
    trigger: str
    trigger_config: AutomationTriggerConfig
    project_id: int | None


@dataclass(slots=True)
class ConditionValidationContext:
    db: AsyncSession
    workspace_id: int
    project_id: int | None
    condition: AutomationCondition
    field_path: str
    value_required: bool


@dataclass(slots=True)
class ActionValidationContext:
    db: AsyncSession
    workspace_id: int
    project_id: int | None
    action: AutomationAction
    field_path: str


TriggerValidateHandler = Callable[[TriggerValidationContext], None]
ConditionValidateHandler = Callable[[ConditionValidationContext], Awaitable[None]]
ConditionMatchHandler = Callable[[AutomationCondition, TaskSnapshot, date], tuple[bool, str | None]]
ActionValidateHandler = Callable[[ActionValidationContext], Awaitable[None]]
ActionApplyHandler = Callable[[ActionContext, AutomationAction, int], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class AutomationTriggerSpec:
    trigger: str
    label: str
    hint: str
    config_fields: tuple[str, ...] = ()
    requires_project: bool = False
    time_based: bool = False
    validate: TriggerValidateHandler | None = None


@dataclass(frozen=True, slots=True)
class AutomationConditionSpec:
    field: str
    label: str
    operators: tuple[str, ...]
    match: ConditionMatchHandler
    validate: ConditionValidateHandler | None = None
    requires_key: bool = False


@dataclass(frozen=True, slots=True)
class AutomationOperatorSpec:
    op: str
    label: str
    needs_value: bool = True


@dataclass(frozen=True, slots=True)
class AutomationActionSpec:
    type: str
    label: str
    capability: str
    config_fields: tuple[str, ...]
    validate: ActionValidateHandler
    apply: ActionApplyHandler
    subtask_requires_task: bool = False

    @property
    def needs_task(self) -> bool:
        """Whether the action requires a task context to run."""
        return self.capability == "task"


TRIGGER_SPECS: dict[str, AutomationTriggerSpec] = {}
CONDITION_SPECS: dict[str, AutomationConditionSpec] = {}
OPERATOR_SPECS: dict[str, AutomationOperatorSpec] = {}
ACTION_SPECS: dict[str, AutomationActionSpec] = {}
_FROZEN = False


def _set_frozen(value: bool) -> None:
    global _FROZEN
    _FROZEN = value


def _ensure_mutable() -> None:
    if _FROZEN:
        raise RuntimeError("automation registry is frozen; thaw it for test registration")


def freeze_automation_registries() -> None:
    """Freeze all automation registries after startup/built-in registration."""
    _set_frozen(True)


def thaw_automation_registries() -> None:
    """Thaw all automation registries for explicit test registration."""
    _set_frozen(False)


@contextmanager
def _temporary_thaw() -> Iterator[None]:
    was_frozen = _FROZEN
    _set_frozen(False)
    try:
        yield
    finally:
        _set_frozen(was_frozen)


def register_trigger_spec(spec: AutomationTriggerSpec) -> AutomationTriggerSpec:
    _ensure_mutable()
    if spec.trigger in TRIGGER_SPECS:
        raise ValueError(f"duplicate automation trigger spec: {spec.trigger!r}")
    TRIGGER_SPECS[spec.trigger] = spec
    return spec


def register_condition_spec(spec: AutomationConditionSpec) -> AutomationConditionSpec:
    _ensure_mutable()
    if spec.field in CONDITION_SPECS:
        raise ValueError(f"duplicate automation condition spec: {spec.field!r}")
    CONDITION_SPECS[spec.field] = spec
    return spec


def register_operator_spec(spec: AutomationOperatorSpec) -> AutomationOperatorSpec:
    _ensure_mutable()
    if spec.op in OPERATOR_SPECS:
        raise ValueError(f"duplicate automation operator spec: {spec.op!r}")
    OPERATOR_SPECS[spec.op] = spec
    return spec


def register_action_spec(spec: AutomationActionSpec) -> AutomationActionSpec:
    _ensure_mutable()
    if spec.type in ACTION_SPECS:
        raise ValueError(f"duplicate automation action spec: {spec.type!r}")
    ACTION_SPECS[spec.type] = spec
    return spec


def unregister_action_spec(action_type: str) -> None:
    _ensure_mutable()
    ACTION_SPECS.pop(action_type, None)


def unregister_condition_spec(field: str) -> None:
    _ensure_mutable()
    CONDITION_SPECS.pop(field, None)


def unregister_trigger_spec(trigger: str) -> None:
    _ensure_mutable()
    TRIGGER_SPECS.pop(trigger, None)


def unregister_operator_spec(op: str) -> None:
    _ensure_mutable()
    OPERATOR_SPECS.pop(op, None)


@contextmanager
def temporary_action_spec(spec: AutomationActionSpec) -> Iterator[AutomationActionSpec]:
    """Register a test/extension action and remove it on exit."""
    with _temporary_thaw():
        register_action_spec(spec)
        try:
            yield spec
        finally:
            unregister_action_spec(spec.type)


@contextmanager
def temporary_condition_spec(spec: AutomationConditionSpec) -> Iterator[AutomationConditionSpec]:
    with _temporary_thaw():
        register_condition_spec(spec)
        try:
            yield spec
        finally:
            unregister_condition_spec(spec.field)


@contextmanager
def temporary_trigger_spec(spec: AutomationTriggerSpec) -> Iterator[AutomationTriggerSpec]:
    with _temporary_thaw():
        register_trigger_spec(spec)
        try:
            yield spec
        finally:
            unregister_trigger_spec(spec.trigger)


@contextmanager
def temporary_operator_spec(spec: AutomationOperatorSpec) -> Iterator[AutomationOperatorSpec]:
    with _temporary_thaw():
        register_operator_spec(spec)
        try:
            yield spec
        finally:
            unregister_operator_spec(spec.op)


# --- built-in specifications ---------------------------------------------------

from app.services import automation_actions as _actions  # noqa: E402
from app.services import automation_conditions as _conditions  # noqa: E402
from app.services import automation_validation as _validation  # noqa: E402

_TRIGGER_BUILTINS: tuple[AutomationTriggerSpec, ...] = (
    AutomationTriggerSpec(
        trigger="task.created",
        label="Task created",
        hint="A task is created in the project.",
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="task.updated",
        label="Task updated",
        hint="A field, tag, assignee or watcher changes.",
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="task.status_changed",
        label="Status changed",
        hint="A task moves to another status.",
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="task.due_soon",
        label="Due soon",
        hint="The scheduler sees a due date inside the window.",
        config_fields=("due_within_days",),
        time_based=True,
        validate=_validation.validate_due_soon_trigger,
    ),
    AutomationTriggerSpec(
        trigger="task.overdue",
        label="Overdue",
        hint="The scheduler sees a past due date.",
        time_based=True,
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="comment.added",
        label="Comment added",
        hint="Someone comments on a task.",
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="form.submitted",
        label="Form submitted (reserved)",
        hint="Accepted now; fires when the forms feature emits the event.",
        validate=_validation.validate_event_trigger,
    ),
    AutomationTriggerSpec(
        trigger="scheduled",
        label="Scheduled",
        hint="Fires on an interval even without a task event.",
        config_fields=("interval_minutes",),
        requires_project=True,
        time_based=True,
        validate=_validation.validate_scheduled_trigger,
    ),
)

_OPERATOR_BUILTINS: tuple[AutomationOperatorSpec, ...] = (
    AutomationOperatorSpec(op="eq", label="is"),
    AutomationOperatorSpec(op="ne", label="is not"),
    AutomationOperatorSpec(op="in", label="is any of"),
    AutomationOperatorSpec(op="not_in", label="is none of"),
    AutomationOperatorSpec(op="contains", label="contains"),
    AutomationOperatorSpec(op="not_contains", label="does not contain"),
    AutomationOperatorSpec(op="is_empty", label="is empty", needs_value=False),
    AutomationOperatorSpec(op="is_not_empty", label="is not empty", needs_value=False),
    AutomationOperatorSpec(op="before", label="is before"),
    AutomationOperatorSpec(op="after", label="is after"),
    AutomationOperatorSpec(op="within_days", label="is within days"),
)

_CONDITION_BUILTINS: tuple[AutomationConditionSpec, ...] = (
    AutomationConditionSpec(
        field="status",
        label="Status",
        operators=("eq", "ne", "in", "not_in", "is_empty", "is_not_empty"),
        match=_conditions.match_status,
        validate=_validation.validate_status_condition,
    ),
    AutomationConditionSpec(
        field="category",
        label="Status category",
        operators=("eq", "ne", "in", "not_in"),
        match=_conditions.match_category,
    ),
    AutomationConditionSpec(
        field="assignee",
        label="Assignee",
        operators=("eq", "ne", "in", "not_in", "is_empty", "is_not_empty"),
        match=_conditions.match_assignee,
        validate=_validation.validate_user_condition,
    ),
    AutomationConditionSpec(
        field="co_assignee",
        label="Co-assignee",
        operators=("eq", "in", "is_empty", "is_not_empty"),
        match=_conditions.match_co_assignee,
        validate=_validation.validate_user_condition,
    ),
    AutomationConditionSpec(
        field="priority",
        label="Priority",
        operators=("eq", "ne", "in", "not_in"),
        match=_conditions.match_priority,
    ),
    AutomationConditionSpec(
        field="tags",
        label="Tags",
        operators=("contains", "not_contains", "is_empty", "is_not_empty"),
        match=_conditions.match_tags,
        validate=_validation.validate_tags_condition,
    ),
    AutomationConditionSpec(
        field="custom_field",
        label="Custom field",
        operators=(
            "eq",
            "ne",
            "in",
            "contains",
            "before",
            "after",
            "is_empty",
            "is_not_empty",
        ),
        match=_conditions.match_custom_field,
        validate=_validation.validate_custom_field_condition,
        requires_key=True,
    ),
    AutomationConditionSpec(
        field="due_date",
        label="Due date",
        operators=("eq", "before", "after", "within_days", "is_empty", "is_not_empty"),
        match=_conditions.match_due_date,
        validate=_validation.validate_date_condition,
    ),
    AutomationConditionSpec(
        field="start_date",
        label="Start date",
        operators=("eq", "before", "after", "within_days", "is_empty", "is_not_empty"),
        match=_conditions.match_start_date,
        validate=_validation.validate_date_condition,
    ),
    AutomationConditionSpec(
        field="title",
        label="Title",
        operators=("eq", "ne", "contains", "not_contains", "is_empty", "is_not_empty"),
        match=_conditions.match_title,
    ),
    AutomationConditionSpec(
        field="description",
        label="Description",
        operators=("eq", "ne", "contains", "not_contains", "is_empty", "is_not_empty"),
        match=_conditions.match_description,
    ),
)

_ACTION_BUILTINS: tuple[AutomationActionSpec, ...] = (
    AutomationActionSpec(
        type="assign",
        label="Assign (replace assignees)",
        capability="task",
        config_fields=("user_id",),
        validate=_validation.validate_assign_like_action,
        apply=_actions.apply_assign,
    ),
    AutomationActionSpec(
        type="add_assignee",
        label="Add assignee",
        capability="task",
        config_fields=("user_id",),
        validate=_validation.validate_assign_like_action,
        apply=_actions.apply_add_assignee,
    ),
    AutomationActionSpec(
        type="set_status",
        label="Set status",
        capability="task",
        config_fields=("status_id", "acknowledge_blockers"),
        validate=_validation.validate_set_status_action,
        apply=_actions.apply_set_status,
    ),
    AutomationActionSpec(
        type="set_priority",
        label="Set priority",
        capability="task",
        config_fields=("priority",),
        validate=_validation.validate_set_priority_action,
        apply=_actions.apply_set_priority,
    ),
    AutomationActionSpec(
        type="set_due_date",
        label="Set due date",
        capability="task",
        config_fields=("date", "date_offset_days"),
        validate=_validation.validate_set_date_action,
        apply=_actions.apply_set_due_date,
    ),
    AutomationActionSpec(
        type="set_start_date",
        label="Set start date",
        capability="task",
        config_fields=("date", "date_offset_days"),
        validate=_validation.validate_set_date_action,
        apply=_actions.apply_set_start_date,
    ),
    AutomationActionSpec(
        type="add_tags",
        label="Add tags",
        capability="task",
        config_fields=("tag_ids",),
        validate=_validation.validate_tags_action,
        apply=_actions.apply_add_tags,
    ),
    AutomationActionSpec(
        type="remove_tags",
        label="Remove tags",
        capability="task",
        config_fields=("tag_ids",),
        validate=_validation.validate_tags_action,
        apply=_actions.apply_remove_tags,
    ),
    AutomationActionSpec(
        type="add_watcher",
        label="Add watcher",
        capability="task",
        config_fields=("user_id",),
        validate=_validation.validate_assign_like_action,
        apply=_actions.apply_add_watcher,
    ),
    AutomationActionSpec(
        type="add_comment",
        label="Add comment",
        capability="task",
        config_fields=("comment_body",),
        validate=_validation.validate_add_comment_action,
        apply=_actions.apply_add_comment,
    ),
    AutomationActionSpec(
        type="notify",
        label="Notify users",
        capability="task",
        config_fields=("user_ids", "title"),
        validate=_validation.validate_notify_action,
        apply=_actions.apply_notify,
    ),
    AutomationActionSpec(
        type="create_task",
        label="Create task",
        capability="project",
        config_fields=("title", "status_id", "priority", "user_id", "subtask"),
        validate=_validation.validate_create_task_action,
        apply=_actions.apply_create_task,
        subtask_requires_task=True,
    ),
    AutomationActionSpec(
        type="call_webhook",
        label="Call webhook",
        capability="project",
        config_fields=("webhook_id",),
        validate=_validation.validate_call_webhook_action,
        apply=_actions.apply_call_webhook,
    ),
    AutomationActionSpec(
        type="set_board",
        label="Move to board",
        capability="task",
        config_fields=("board_id",),
        validate=_validation.validate_set_board_action,
        apply=_actions.apply_set_board,
    ),
    AutomationActionSpec(
        type="set_custom_field",
        label="Set custom field",
        capability="task",
        config_fields=("key", "value"),
        validate=_validation.validate_set_custom_field_action,
        apply=_actions.apply_set_custom_field,
    ),
)


def _register_builtins() -> None:
    for trigger_spec in _TRIGGER_BUILTINS:
        register_trigger_spec(trigger_spec)
    for operator_spec in _OPERATOR_BUILTINS:
        register_operator_spec(operator_spec)
    for condition_spec in _CONDITION_BUILTINS:
        register_condition_spec(condition_spec)
    for action_spec in _ACTION_BUILTINS:
        register_action_spec(action_spec)


_register_builtins()
freeze_automation_registries()
