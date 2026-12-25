"""Automation rule validation handlers.

Each built-in action, condition field and trigger registers a handler in
:mod:`app.services.automation_registry`. The dispatchers here look the spec
up by key, so adding an action/condition/trigger never edits an if/elif
chain; all live-row checks stay in this module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select

from app.errors import AppError, validation_error
from app.models import (
    Board,
    CustomField,
    Project,
    ProjectCustomField,
    Tag,
    TaskStatus,
    User,
    WebhookSubscription,
)
from app.services.authz import effective_project_role, has_role, workspace_role_for
from app.services.automation_conditions import as_date, int_set

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.schemas.automations import (
        AutomationAction,
        AutomationConditions,
        AutomationTriggerConfig,
    )
    from app.services.automation_registry import (
        ActionValidationContext,
        ConditionValidationContext,
        TriggerValidationContext,
    )


def _invalid(field: str, detail: str, code: str = "invalid_automation") -> AppError:
    return validation_error(code, "Automation rule is invalid.", field, detail)


async def _active_user(db: AsyncSession, user_id: int, field: str) -> User:
    user = await db.get(User, user_id)
    if user is None or user.is_disabled:
        raise _invalid(field, "The referenced user does not exist or is disabled.")
    return user


async def _status_in_workspace(db: AsyncSession, workspace_id: int, status_id: int) -> bool:
    return (
        await db.scalar(
            select(TaskStatus.id)
            .join(Project, Project.id == TaskStatus.project_id)
            .where(
                TaskStatus.id == status_id,
                Project.workspace_id == workspace_id,
                Project.deleted_at.is_(None),
            )
            .limit(1)
        )
    ) is not None


# --- trigger validation --------------------------------------------------------


def validate_scheduled_trigger(ctx: TriggerValidationContext) -> None:
    if ctx.project_id is None:
        raise _invalid(
            "trigger",
            "Scheduled rules must be project-scoped: their actions need a project.",
        )
    if ctx.trigger_config.interval_minutes is None:
        raise _invalid(
            "trigger_config.interval_minutes",
            "The scheduled trigger needs an interval in minutes.",
        )
    if ctx.trigger_config.due_within_days is not None:
        raise _invalid(
            "trigger_config.due_within_days",
            "Only the due-soon trigger uses a day window.",
        )


def validate_due_soon_trigger(ctx: TriggerValidationContext) -> None:
    if ctx.trigger_config.interval_minutes is not None:
        raise _invalid(
            "trigger_config.interval_minutes",
            "Only the scheduled trigger uses an interval.",
        )


def validate_event_trigger(ctx: TriggerValidationContext) -> None:
    if ctx.trigger_config.interval_minutes is not None:
        raise _invalid(
            "trigger_config.interval_minutes",
            "Only the scheduled trigger uses an interval.",
        )
    if ctx.trigger_config.due_within_days is not None:
        raise _invalid(
            "trigger_config.due_within_days",
            "Only the due-soon trigger uses a day window.",
        )


def validate_trigger_config(
    trigger: str,
    trigger_config: AutomationTriggerConfig,
    *,
    project_id: int | None,
) -> None:
    from app.services.automation_registry import TRIGGER_SPECS, TriggerValidationContext

    spec = TRIGGER_SPECS.get(trigger)
    if spec is None:
        raise _invalid("trigger", "Unsupported trigger.")
    if spec.validate is not None:
        spec.validate(
            TriggerValidationContext(
                trigger=trigger,
                trigger_config=trigger_config,
                project_id=project_id,
            )
        )


# --- condition validation ------------------------------------------------------


async def validate_custom_field_condition(ctx: ConditionValidationContext) -> None:
    cond = ctx.condition
    if not cond.key:
        raise _invalid(f"{ctx.field_path}.key", "Name the custom field to test.")
    exists = select(CustomField.id).where(CustomField.name == cond.key)
    if ctx.project_id is not None:
        exists = exists.where(
            CustomField.id.in_(
                select(ProjectCustomField.field_id).where(
                    ProjectCustomField.project_id == ctx.project_id
                )
            )
        )
    else:
        exists = exists.where(CustomField.workspace_id == ctx.workspace_id)
    if await ctx.db.scalar(exists.limit(1)) is None:
        raise _invalid(f"{ctx.field_path}.key", "That custom field is not available here.")


async def validate_user_condition(ctx: ConditionValidationContext) -> None:
    for user_id in sorted(int_set(ctx.condition.value)):
        await _active_user(ctx.db, user_id, f"{ctx.field_path}.value")


async def validate_status_condition(ctx: ConditionValidationContext) -> None:
    for status_id in sorted(int_set(ctx.condition.value)):
        if ctx.project_id is not None:
            row = await ctx.db.get(TaskStatus, status_id)
            if row is None or row.project_id != ctx.project_id:
                raise _invalid(
                    f"{ctx.field_path}.value",
                    "That status does not belong to this project.",
                )
        elif not await _status_in_workspace(ctx.db, ctx.workspace_id, status_id):
            raise _invalid(
                f"{ctx.field_path}.value",
                "That status does not belong to this workspace.",
            )


async def validate_tags_condition(ctx: ConditionValidationContext) -> None:
    for tag_id in sorted(int_set(ctx.condition.value)):
        tag = await ctx.db.get(Tag, tag_id)
        if tag is None or tag.workspace_id != ctx.workspace_id:
            raise _invalid(f"{ctx.field_path}.value", "That tag does not belong to this workspace.")


async def validate_date_condition(ctx: ConditionValidationContext) -> None:
    if not ctx.value_required:
        return
    cond = ctx.condition
    if cond.op == "within_days":
        try:
            days = int(str(cond.value))
        except TypeError, ValueError:
            raise _invalid(f"{ctx.field_path}.value", "Use a non-negative day count.") from None
        if days < 0:
            raise _invalid(f"{ctx.field_path}.value", "Use a non-negative day count.")
    elif as_date(cond.value) is None:
        raise _invalid(f"{ctx.field_path}.value", "Use an ISO date (YYYY-MM-DD).")


async def validate_conditions(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    conditions: AutomationConditions,
) -> None:
    from app.services.automation_registry import (
        CONDITION_SPECS,
        OPERATOR_SPECS,
        ConditionValidationContext,
    )

    for index, cond in enumerate(conditions.items):
        field_path = f"conditions.items.{index}"
        spec = CONDITION_SPECS.get(cond.field)
        allowed = spec.operators if spec is not None else ()
        if cond.op not in allowed:
            raise _invalid(
                f"{field_path}.op",
                f"Operator {cond.op!r} is not valid for field {cond.field!r}.",
            )
        operator = OPERATOR_SPECS.get(cond.op)
        value_required = operator.needs_value if operator is not None else True
        if value_required and cond.value is None:
            raise _invalid(f"{field_path}.value", "This operator needs a value.")
        if spec is not None and spec.validate is not None:
            await spec.validate(
                ConditionValidationContext(
                    db=db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    condition=cond,
                    field_path=field_path,
                    value_required=value_required,
                )
            )


# --- action validation ---------------------------------------------------------


async def validate_assign_like_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    field = ctx.field_path
    if action.user_id is None:
        raise _invalid(f"{field}.user_id", "Choose a user.")
    user = await _active_user(ctx.db, action.user_id, f"{field}.user_id")
    if ctx.project_id is not None:
        project = await ctx.db.get(Project, ctx.project_id)
        if project is None or await effective_project_role(ctx.db, user, project) is None:
            raise _invalid(
                f"{field}.user_id",
                "The user has no access to this project.",
            )
    elif not has_role(await workspace_role_for(ctx.db, user, ctx.workspace_id), "viewer"):
        # Guests rank below viewer: a workspace-wide automation must not
        # assign/watch them on projects they were never granted.
        raise _invalid(f"{field}.user_id", "The user has no access to this workspace.")


async def _validate_status_reference(
    db: AsyncSession, *, workspace_id: int, project_id: int | None, status_id: int, field: str
) -> None:
    if project_id is not None:
        status = await db.get(TaskStatus, status_id)
        if status is None or status.project_id != project_id:
            raise _invalid(field, "That status does not belong to this project.")
    elif not await _status_in_workspace(db, workspace_id, status_id):
        raise _invalid(field, "That status does not belong to this workspace.")


async def validate_set_status_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if action.status_id is None:
        raise _invalid(f"{ctx.field_path}.status_id", "Choose a status.")
    await _validate_status_reference(
        ctx.db,
        workspace_id=ctx.workspace_id,
        project_id=ctx.project_id,
        status_id=action.status_id,
        field=f"{ctx.field_path}.status_id",
    )


async def validate_set_priority_action(ctx: ActionValidationContext) -> None:
    if ctx.action.priority is None:
        raise _invalid(f"{ctx.field_path}.priority", "Choose a priority.")


async def validate_set_date_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if (action.date is None) == (action.date_offset_days is None):
        raise _invalid(ctx.field_path, "Set exactly one of date or date_offset_days.")


async def validate_tags_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if not action.tag_ids:
        raise _invalid(f"{ctx.field_path}.tag_ids", "Choose at least one tag.")
    for tag_id in action.tag_ids:
        tag = await ctx.db.get(Tag, tag_id)
        if tag is None or tag.workspace_id != ctx.workspace_id:
            raise _invalid(
                f"{ctx.field_path}.tag_ids", "That tag does not belong to this workspace."
            )


async def validate_add_comment_action(ctx: ActionValidationContext) -> None:
    if not ctx.action.comment_body:
        raise _invalid(f"{ctx.field_path}.comment_body", "Write the comment body.")


async def validate_notify_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if not action.user_ids:
        raise _invalid(f"{ctx.field_path}.user_ids", "Choose at least one recipient.")
    for user_id in action.user_ids:
        await _active_user(ctx.db, user_id, f"{ctx.field_path}.user_ids")


async def validate_create_task_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if not action.title:
        raise _invalid(f"{ctx.field_path}.title", "Write the task title.")
    if action.status_id is not None:
        await _validate_status_reference(
            ctx.db,
            workspace_id=ctx.workspace_id,
            project_id=ctx.project_id,
            status_id=action.status_id,
            field=f"{ctx.field_path}.status_id",
        )


async def validate_call_webhook_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if action.webhook_id is None:
        raise _invalid(f"{ctx.field_path}.webhook_id", "Choose a webhook.")
    subscription = await ctx.db.get(WebhookSubscription, action.webhook_id)
    if subscription is None:
        raise _invalid(f"{ctx.field_path}.webhook_id", "That webhook does not exist.")
    if ctx.project_id is not None:
        if subscription.project_id != ctx.project_id:
            raise _invalid(
                f"{ctx.field_path}.webhook_id",
                "That webhook belongs to another project.",
            )
    else:
        owner = await ctx.db.get(Project, subscription.project_id)
        if owner is None or owner.workspace_id != ctx.workspace_id:
            raise _invalid(
                f"{ctx.field_path}.webhook_id",
                "That webhook belongs to another workspace.",
            )


async def validate_set_board_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if action.board_id is None:
        raise _invalid(f"{ctx.field_path}.board_id", "Choose a board.")
    board = await ctx.db.get(Board, action.board_id)
    if board is None:
        raise _invalid(f"{ctx.field_path}.board_id", "That board does not exist.")
    if ctx.project_id is not None:
        if board.project_id != ctx.project_id:
            raise _invalid(f"{ctx.field_path}.board_id", "That board belongs to another project.")
    else:
        owner = await ctx.db.get(Project, board.project_id)
        if owner is None or owner.workspace_id != ctx.workspace_id:
            raise _invalid(f"{ctx.field_path}.board_id", "That board belongs to another workspace.")


async def validate_set_custom_field_action(ctx: ActionValidationContext) -> None:
    action = ctx.action
    if not action.key:
        raise _invalid(f"{ctx.field_path}.key", "Name the custom field.")
    if action.value is None:
        raise _invalid(f"{ctx.field_path}.value", "Provide the new value.")
    exists = select(CustomField.id).where(CustomField.name == action.key)
    if ctx.project_id is not None:
        exists = exists.where(
            CustomField.id.in_(
                select(ProjectCustomField.field_id).where(
                    ProjectCustomField.project_id == ctx.project_id
                )
            )
        )
    else:
        exists = exists.where(CustomField.workspace_id == ctx.workspace_id)
    if await ctx.db.scalar(exists.limit(1)) is None:
        raise _invalid(f"{ctx.field_path}.key", "That custom field is not available here.")


async def validate_action_target(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    action: AutomationAction,
    field_path: str,
) -> None:
    from app.services.automation_registry import ACTION_SPECS, ActionValidationContext

    spec = ACTION_SPECS.get(action.type)
    if spec is None:
        raise _invalid(field_path, f"Unsupported action {action.type!r}.")
    await spec.validate(
        ActionValidationContext(
            db=db,
            workspace_id=workspace_id,
            project_id=project_id,
            action=action,
            field_path=field_path,
        )
    )
