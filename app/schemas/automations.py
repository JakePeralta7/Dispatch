"""Automation rule, run-log and dry-run models (EAB-91).

Request models are strict (unknown keys are 422) because rules are executed
JSON: a typo such as ``asign`` must fail at write time, never silently do
nothing at run time. Trigger-specific and action-specific requirements are
validated by :mod:`app.services.automations` so the rules can reference live
rows (statuses, users, tags) the schema cannot know.

Reads expose the stored JSON as typed lists plus the optimistic ``version`` and
the actor snapshot of the last edit. Run summaries omit nothing sensitive --
action results never contain secrets -- so the run-log viewer gets the full
detail in one shape.
"""

from __future__ import annotations

from datetime import date as DateType
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models import AutomationRule, AutomationRun
from app.schemas.common import Name150
from app.vocabularies import (
    AutomationActionType,
    AutomationConditionField,
    AutomationOperator,
    AutomationRunSource,
    AutomationRunStatus,
    AutomationTrigger,
    TaskPriority,
)

DescriptionText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
CommentText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)
]
TitleTemplate = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


#: One authored condition/action value. Lists are capped: JSONB rows and the
#: per-id validation loops must not be bounded only by the HTTP body size.
AutomationValue = (
    str | int | float | bool | Annotated[list[str | int], Field(max_length=100)] | None
)


class AutomationCondition(_Strict):
    """One predicate. ``key`` names the custom field when field is custom_field."""

    field: AutomationConditionField
    op: AutomationOperator
    value: AutomationValue = None
    key: str | None = None


class AutomationConditions(_Strict):
    """Condition tree: every item (match=all) or any item (match=any)."""

    match: Literal["all", "any"] = "all"
    items: list[AutomationCondition] = Field(default_factory=list, max_length=20)


class AutomationAction(_Strict):
    """One ordered action. Only the fields its type needs may be set."""

    type: AutomationActionType
    user_id: int | None = None
    user_ids: list[int] | None = Field(default=None, max_length=100)
    status_id: int | None = None
    priority: TaskPriority | None = None
    #: set_status: proceed past a warn-policy dependency block.
    acknowledge_blockers: bool | None = None
    date: DateType | None = None
    date_offset_days: int | None = Field(default=None, ge=-3650, le=3650)
    tag_ids: list[int] | None = Field(default=None, max_length=100)
    comment_body: CommentText | None = None
    title: TitleTemplate | None = None
    subtask: bool | None = None
    webhook_id: int | None = None
    board_id: int | None = None
    #: set_custom_field: the enabled field's name and its new value.
    key: str | None = None
    value: AutomationValue = None


class AutomationTriggerConfig(_Strict):
    """Time-based trigger options (ignored by event triggers)."""

    #: scheduled: fire at most once per interval.
    interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    #: due_soon: days ahead of the due date that count as "soon".
    due_within_days: int | None = Field(default=None, ge=1, le=30)


class AutomationRuleCreate(_Strict):
    name: Name150
    description: DescriptionText | None = None
    trigger: AutomationTrigger
    trigger_config: AutomationTriggerConfig = Field(default_factory=AutomationTriggerConfig)
    conditions: AutomationConditions = Field(default_factory=AutomationConditions)
    actions: list[AutomationAction] = Field(min_length=1, max_length=25)
    is_enabled: bool = True
    run_as_user_id: int | None = None
    position: int | None = Field(default=None, ge=0)


class AutomationRulePatch(_Strict):
    """PATCH body; ``version`` is the optimistic-concurrency token (required).

    The service rejects an omitted version as a 409 exactly like a stale one:
    a rule edit must be based on a read, never blind.
    """

    name: Name150 | None = None
    description: DescriptionText | None = None
    trigger: AutomationTrigger | None = None
    trigger_config: AutomationTriggerConfig | None = None
    conditions: AutomationConditions | None = None
    actions: list[AutomationAction] | None = Field(default=None, min_length=1, max_length=25)
    is_enabled: bool | None = None
    run_as_user_id: int | None = None
    position: int | None = Field(default=None, ge=0)
    version: int | None = None


class AutomationRuleRead(BaseModel):
    id: int
    workspace_id: int
    project_id: int | None
    name: str
    description: str | None
    trigger: AutomationTrigger
    trigger_config: dict[str, object]
    conditions: AutomationConditions
    actions: list[AutomationAction]
    is_enabled: bool
    run_as_user_id: int | None
    created_by_id: int | None
    updated_by_id: int | None
    version: int
    position: int
    last_triggered_at: datetime | None
    last_run_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AutomationRunRead(BaseModel):
    id: int
    rule_id: int
    rule_version: int
    trigger: AutomationTrigger
    source: AutomationRunSource
    activity_id: int | None
    task_id: int | None
    actor_id: int | None
    depth: int
    attempt: int
    status: AutomationRunStatus
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    error: str | None
    actions: list[dict[str, object]]
    created_at: datetime
    updated_at: datetime


class AutomationDryRunSample(_Strict):
    """Synthetic task state when no task_id is given."""

    title: str | None = None
    description: str | None = None
    status_id: int | None = None
    priority: TaskPriority | None = None
    assignee_ids: list[int] = Field(default_factory=list, max_length=100)
    tag_ids: list[int] = Field(default_factory=list, max_length=100)
    custom_fields: dict[str, object] = Field(default_factory=dict)
    due_date: DateType | None = None
    start_date: DateType | None = None


class AutomationDryRunRequest(_Strict):
    task_id: int | None = None
    sample: AutomationDryRunSample | None = None


class AutomationConditionResult(BaseModel):
    index: int
    field: str
    op: str
    matched: bool
    actual: str | None = None


class AutomationActionPreview(BaseModel):
    index: int
    type: str
    valid: bool
    detail: str | None = None


class AutomationDryRunRead(BaseModel):
    """Simulation result: condition scoring plus a validated action plan."""

    rule_id: int
    matched: bool
    score: float
    conditions: list[AutomationConditionResult]
    actions: list[AutomationActionPreview]


class AutomationTriggerSpecRead(BaseModel):
    """Display and capability metadata for one registered trigger."""

    trigger: str
    label: str
    hint: str
    config_fields: list[str] = Field(default_factory=list)
    requires_project: bool
    time_based: bool


class AutomationConditionSpecRead(BaseModel):
    """Display and operator metadata for one registered condition field."""

    field: str
    label: str
    operators: list[str] = Field(default_factory=list)
    requires_key: bool


class AutomationOperatorSpecRead(BaseModel):
    """Display metadata for one registered condition operator."""

    op: str
    label: str
    needs_value: bool


class AutomationActionSpecRead(BaseModel):
    """Display and requirement metadata for one registered action."""

    type: str
    label: str
    capability: str
    needs_task: bool
    config_fields: list[str] = Field(default_factory=list)


class AutomationCatalogRead(BaseModel):
    """Static vocabulary the builder UI and MCP tool descriptions share."""

    triggers: list[str]
    condition_fields: list[str]
    operators: list[str]
    action_types: list[str]
    run_statuses: list[str]
    #: Structured specs projected from the same registry as the lists above;
    #: additive metadata for UI option generation and MCP descriptions.
    trigger_specs: list[AutomationTriggerSpecRead] = Field(default_factory=list)
    condition_specs: list[AutomationConditionSpecRead] = Field(default_factory=list)
    operator_specs: list[AutomationOperatorSpecRead] = Field(default_factory=list)
    action_specs: list[AutomationActionSpecRead] = Field(default_factory=list)


def automation_rule_read(row: AutomationRule) -> AutomationRuleRead:
    return AutomationRuleRead(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        trigger=row.trigger,  # type: ignore[arg-type]
        trigger_config=dict(row.trigger_config or {}),
        conditions=AutomationConditions.model_validate(row.conditions or {}),
        actions=[AutomationAction.model_validate(item) for item in row.actions or []],
        is_enabled=row.is_enabled,
        run_as_user_id=row.run_as_user_id,
        created_by_id=row.created_by_id,
        updated_by_id=row.updated_by_id,
        version=row.version,
        position=row.position,
        last_triggered_at=row.last_triggered_at,
        last_run_at=row.last_run_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def automation_run_read(row: AutomationRun) -> AutomationRunRead:
    return AutomationRunRead(
        id=row.id,
        rule_id=row.rule_id,
        rule_version=row.rule_version,
        trigger=row.trigger,  # type: ignore[arg-type]
        source=row.source,  # type: ignore[arg-type]
        activity_id=row.activity_id,
        task_id=row.task_id,
        actor_id=row.actor_id,
        depth=row.depth,
        attempt=row.attempt,
        status=row.status,  # type: ignore[arg-type]
        scheduled_for=row.scheduled_for,
        started_at=row.started_at,
        finished_at=row.finished_at,
        duration_ms=row.duration_ms,
        error=row.error,
        actions=[dict(item) for item in row.actions or []],
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
