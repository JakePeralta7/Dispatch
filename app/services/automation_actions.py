"""Automation action execution handlers and run context.

Every built-in action is registered as an ``AutomationActionSpec`` in
:mod:`app.services.automation_registry`; the spec's ``apply`` handler is one
of the handlers below. ``execute_action`` resolves the handler by type so
adding an action requires no core switch edits.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.activity import record_activity
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    AutomationRule,
    AutomationRun,
    Board,
    Comment,
    Project,
    Tag,
    Task,
    TaskAssignee,
    TaskTag,
    TaskWatcher,
    User,
    WebhookDelivery,
    WebhookSubscription,
    utcnow,
)
from app.schemas.automations import AutomationAction
from app.schemas.tasks import TaskCreate
from app.services.automation_validation import _invalid
from app.services.custom_fields import (
    apply_task_field_plan,
    enabled_fields,
    plan_task_fields,
    task_value_rows,
)
from app.services.notifications import (
    create_notification,
    notify_assignees,
    notify_task_event,
    task_key,
    task_recipients,
    user_can_access_project,
)
from app.services.tasks.core import _eligible_user, _validate_status
from app.services.tasks.dependencies import _transition_with_dependencies
from app.services.tasks.materialize import _complete_task_recurrence
from app.services.tasks.mutations import _create_task_flush
from app.services.tasks.positions import _column_locks, _compute_position_key

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class _ActionSkipped(Exception):
    """A validated action cannot apply to this run's context (not an error)."""


@dataclass(slots=True)
class ActionContext:
    db: AsyncSession
    rule: AutomationRule
    run: AutomationRun
    task: Task | None
    project: Project | None
    actor: User | None
    activities: list[ActivityEventRow] = dataclass_field(default_factory=list)


#: Backwards-compatible private alias used by the engine module.
_ActionContext = ActionContext


def _require_task(ctx: ActionContext) -> Task:
    if ctx.task is None:
        raise _ActionSkipped("Needs a task context.")
    return ctx.task


def _require_project(ctx: ActionContext) -> Project:
    if ctx.project is None:
        raise _ActionSkipped("Needs a project context.")
    return ctx.project


async def _record_action_activity(
    ctx: ActionContext,
    task: Task,
    verb: str,
    changes: dict[str, object] | None = None,
) -> ActivityEventRow:
    row = await record_activity(
        ctx.db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=ctx.actor.id if ctx.actor is not None else None,
        verb=verb,
        changes=changes,
    )
    ctx.activities.append(row)
    return row


_TEMPLATE = re.compile(r"\{([a-z_.]+)\}")


def _render(template: str, task: Task | None, project: Project | None) -> str:
    key = ""
    if task is not None and project is not None:
        key = f"{project.key_prefix}-{task.task_number}"
    values = {
        "task.title": task.title if task is not None else "",
        "task.key": key,
        "project.name": project.name if project is not None else "",
    }
    return _TEMPLATE.sub(lambda match: values.get(match.group(1), match.group(0)), template)


def _action_date(action: AutomationAction) -> date:
    if action.date is not None:
        return action.date
    return utcnow().date() + timedelta(days=int(action.date_offset_days or 0))


async def apply_assign(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if action.user_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.user_id", "Choose a user.")
    user = await _eligible_user(db, project, action.user_id, f"actions.{index}.user_id")
    await db.execute(delete(TaskAssignee).where(TaskAssignee.task_id == task.id))
    db.add(TaskAssignee(task_id=task.id, user_id=user.id, is_primary=True))
    task.assignee_id = user.id
    task.version += 1
    await _record_action_activity(
        ctx,
        task,
        "task.assignee_added",
        {"user_id": user.id, "primary_id": task.assignee_id == user.id},
    )
    if ctx.actor is not None:
        await notify_assignees(
            db,
            task=task,
            project=project,
            actor=ctx.actor,
            user_ids=[user.id],
        )
    return f"assigned user {user.id}"


async def apply_add_assignee(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if action.user_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.user_id", "Choose a user.")
    user = await _eligible_user(db, project, action.user_id, f"actions.{index}.user_id")
    existing_assignee = await db.get(TaskAssignee, (task.id, user.id))
    if existing_assignee is None:
        primary = task.assignee_id is None
        db.add(TaskAssignee(task_id=task.id, user_id=user.id, is_primary=primary))
        if primary:
            task.assignee_id = user.id
    task.version += 1
    await _record_action_activity(
        ctx,
        task,
        "task.assignee_added",
        {"user_id": user.id, "primary_id": task.assignee_id == user.id},
    )
    if ctx.actor is not None:
        await notify_assignees(
            db,
            task=task,
            project=project,
            actor=ctx.actor,
            user_ids=[user.id],
        )
    return f"assigned user {user.id}"


async def apply_set_status(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if action.status_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.status_id", "Choose a status.")
    current = await _validate_status(db, project, task.status_id)
    target = await _validate_status(db, project, action.status_id)
    if current.id != target.id:
        await _column_locks(db, project.id, [current.id, target.id])
        current = await _validate_status(db, project, task.status_id)
        target = await _validate_status(db, project, action.status_id)
        position = await _compute_position_key(
            db,
            project_id=project.id,
            status_id=target.id,
            after=None,
            before=None,
            exclude_id=task.id,
        )
        # Same transition owner as the user move path: dependency policy
        # (off/warn/block with explicit acknowledgement), unblock notices,
        # and completed_at invariants.
        unblocked = await _transition_with_dependencies(
            db,
            project,
            task,
            current,
            target,
            new_position=position,
            acknowledge=action.acknowledge_blockers is True,
            actor_id=ctx.actor.id if ctx.actor is not None else None,
        )
        ctx.activities.extend(unblocked)
        if ctx.actor is not None:
            # Entering done materialises the next recurring occurrence,
            # exactly like the PATCH/move completion path.
            ctx.activities.extend(
                await _complete_task_recurrence(
                    db,
                    ctx.actor,
                    task,
                    current_status=current,
                    target_status=target,
                )
            )
        task.version += 1
        await _record_action_activity(
            ctx,
            task,
            "task.moved",
            {"from_status_id": current.id, "to_status_id": target.id},
        )
    return f"status {target.id}"


async def apply_set_priority(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    task = _require_task(ctx)
    if action.priority is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.priority", "Choose a priority.")
    task.priority = action.priority
    task.version += 1
    await _record_action_activity(
        ctx, task, "task.field_changed", {"priority": {"to": action.priority}}
    )
    return f"priority {action.priority}"


async def apply_set_due_date(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    task = _require_task(ctx)
    value = _action_date(action)
    task.due_date = value
    task.version += 1
    await _record_action_activity(
        ctx,
        task,
        "task.field_changed",
        {"due_date": {"to": value.isoformat()}},
    )
    return f"due_date {value.isoformat()}"


async def apply_set_start_date(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    task = _require_task(ctx)
    value = _action_date(action)
    task.start_date = value
    task.version += 1
    await _record_action_activity(
        ctx,
        task,
        "task.field_changed",
        {"start_date": {"to": value.isoformat()}},
    )
    return f"start_date {value.isoformat()}"


async def apply_add_tags(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    tag_ids = action.tag_ids or []
    for tag_id in tag_ids:
        tag = await db.get(Tag, tag_id)
        if tag is None or tag.workspace_id != task.workspace_id:
            raise _invalid(
                f"actions.{index}.tag_ids",
                "That tag does not belong to this workspace.",
            )
        await db.execute(
            pg_insert(TaskTag).values(task_id=task.id, tag_id=tag_id).on_conflict_do_nothing()
        )
    tag_changes: list[int] = []
    for tag_id in tag_ids:
        result = await db.execute(
            pg_insert(TaskTag).values(task_id=task.id, tag_id=tag_id).on_conflict_do_nothing()
        )
        if int(getattr(result, "rowcount", 0) or 0) > 0:
            tag_changes.append(tag_id)
    if tag_changes:
        task.version += 1
        for tag_id in tag_changes:
            # One row per tag, matching the normal taxonomy writer.
            await _record_action_activity(ctx, task, "task.tag_added", {"tag_id": tag_id})
    return f"added {len(tag_changes)} tag(s)"


async def apply_remove_tags(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    tag_ids = action.tag_ids or []
    for tag_id in tag_ids:
        tag = await db.get(Tag, tag_id)
        if tag is None or tag.workspace_id != task.workspace_id:
            raise _invalid(
                f"actions.{index}.tag_ids",
                "That tag does not belong to this workspace.",
            )
        await db.execute(
            delete(TaskTag).where(TaskTag.task_id == task.id, TaskTag.tag_id == tag_id)
        )
    tag_changes: list[int] = []
    for tag_id in tag_ids:
        result = await db.execute(
            delete(TaskTag).where(TaskTag.task_id == task.id, TaskTag.tag_id == tag_id)
        )
        if int(getattr(result, "rowcount", 0) or 0) > 0:
            tag_changes.append(tag_id)
    if tag_changes:
        task.version += 1
        for tag_id in tag_changes:
            await _record_action_activity(ctx, task, "task.tag_removed", {"tag_id": tag_id})
    return f"removed {len(tag_changes)} tag(s)"


async def apply_add_watcher(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if action.user_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.user_id", "Choose a user.")
    user = await _eligible_user(db, project, action.user_id, f"actions.{index}.user_id")
    await db.execute(
        pg_insert(TaskWatcher).values(task_id=task.id, user_id=user.id).on_conflict_do_nothing()
    )
    await _record_action_activity(ctx, task, "task.watcher_added", {"user_id": user.id})
    await create_notification(
        db,
        user_id=user.id,
        type="task_update",
        title=f"You are watching {task_key(project, task)}",
        body=task.title,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=ctx.actor.id if ctx.actor is not None else None,
        url_path=f"/projects/{task.project_id}?task={task.id}",
        payload={"rule_id": ctx.rule.id, "rule_name": ctx.rule.name},
    )
    return f"watching user {user.id}"


async def apply_add_comment(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    if ctx.actor is None:
        raise _ActionSkipped("A comment needs an acting user.")
    comment = Comment(
        task_id=task.id,
        author_id=ctx.actor.id,
        body_text=action.comment_body or "",
        body_json=None,
    )
    db.add(comment)
    await db.flush()
    row = await _record_action_activity(ctx, task, "comment.added", {"comment_id": comment.id})
    project = _require_project(ctx)
    await notify_task_event(
        db,
        task=task,
        project=project,
        actor=ctx.actor,
        type="comment",
        title=f"{ctx.actor.display_name} commented via automation",
        body=action.comment_body,
        activity_id=row.id,
    )
    return f"comment {comment.id}"


async def apply_notify(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if action.user_ids:
        users = list(
            (
                await db.scalars(
                    select(User)
                    .where(User.id.in_(action.user_ids), User.is_disabled.is_(False))
                    .order_by(User.id)
                )
            ).all()
        )
        users = [user for user in users if await user_can_access_project(db, user, task.project_id)]
    else:
        users = await task_recipients(
            db, task, exclude_user_ids=[ctx.actor.id] if ctx.actor else []
        )
    key = task_key(project, task)
    title = _render(action.title or f"Automation {ctx.rule.name}: {key}", task, project)
    for user in users:
        await create_notification(
            db,
            user_id=user.id,
            type="task_update",
            title=title,
            body=task.title,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=ctx.actor.id if ctx.actor is not None else None,
            url_path=f"/projects/{task.project_id}?task={task.id}",
            payload={
                "rule_id": ctx.rule.id,
                "rule_name": ctx.rule.name,
                "task_key": key,
            },
        )
    return f"notified {len(users)} user(s)"


async def apply_create_task(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    project = _require_project(ctx)
    if action.subtask and ctx.task is None:
        raise _ActionSkipped("A subtask action needs a parent task.")
    if ctx.actor is None:
        raise _ActionSkipped("Creating a task needs an acting user.")
    title = _render(action.title or "Automation task", ctx.task, project)
    status_id = action.status_id
    if status_id is None and ctx.task is not None:
        status_id = ctx.task.status_id
    created, row = await _create_task_flush(
        db,
        ctx.actor,
        project,
        TaskCreate(
            title=title[:500],
            status_id=status_id,
            priority=action.priority or "none",
            assignee_id=action.user_id,
            parent_task_id=ctx.task.id if action.subtask and ctx.task else None,
        ),
    )
    ctx.activities.append(row)
    return f"created task {created.id}"


async def apply_call_webhook(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    project = _require_project(ctx)
    if action.webhook_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.webhook_id", "Choose a webhook.")
    subscription = await db.get(WebhookSubscription, action.webhook_id)
    if subscription is None or subscription.project_id != project.id:
        raise _invalid(
            f"actions.{index}.webhook_id",
            "That webhook does not belong to this project.",
        )
    if not subscription.is_active:
        raise _ActionSkipped("The webhook subscription is disabled.")
    if "automation.rule_fired" not in (subscription.event_types or []):
        raise _ActionSkipped("The webhook subscription does not select automation.rule_fired.")
    source_task = ctx.task
    occurred = utcnow()
    # Same envelope as activity-driven deliveries, so receivers have one
    # payload shape to verify and parse.
    db.add(
        WebhookDelivery(
            subscription_id=subscription.id,
            activity_id=None,
            event_type="automation.rule_fired",
            payload={
                "event": "automation.rule_fired",
                "activity_id": None,
                "activity_verb": "automation.rule_fired",
                "project_id": project.id,
                "task_id": source_task.id if source_task is not None else None,
                "actor_id": ctx.actor.id if ctx.actor is not None else None,
                "changes": {
                    "rule_id": ctx.rule.id,
                    "rule_name": ctx.rule.name,
                    "trigger": ctx.run.trigger,
                    "task_key": (
                        task_key(project, source_task) if source_task is not None else None
                    ),
                    "actions": [
                        str(item.get("type"))
                        for item in (ctx.rule.actions or [])
                        if isinstance(item, dict)
                    ],
                },
                "occurred_at": occurred.isoformat(),
            },
            status="pending",
            attempt_count=0,
            next_attempt_at=occurred,
        )
    )
    return f"queued webhook {subscription.id}"


async def apply_set_board(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    if action.board_id is None:  # pragma: no cover - validated on save
        raise _invalid(f"actions.{index}.board_id", "Choose a board.")
    board = await db.get(Board, action.board_id)
    if board is None or board.project_id != task.project_id:
        raise _invalid(f"actions.{index}.board_id", "That board belongs to another project.")
    task.board_id = board.id
    task.version += 1
    await _record_action_activity(ctx, task, "task.field_changed", {"board_id": {"to": board.id}})
    return f"board {board.id}"


async def apply_set_custom_field(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    task = _require_task(ctx)
    project = _require_project(ctx)
    if not action.key or action.value is None:  # pragma: no cover - validated
        raise _invalid(f"actions.{index}.key", "Name the field and its value.")
    entry = next(
        (item for item in await enabled_fields(db, project.id) if item.field.name == action.key),
        None,
    )
    if entry is None:
        raise _invalid(f"actions.{index}.key", "That custom field is not enabled here.")
    existing_values = await task_value_rows(db, task.id)
    plan = await plan_task_fields(
        db,
        project,
        legacy={entry.field.name: action.value},
        legacy_provided=True,
        current_legacy=task.custom_fields,
        existing=existing_values,
    )
    changed = await apply_task_field_plan(db, task, plan, existing_values)
    if changed:
        task.version += 1
        await _record_action_activity(
            ctx,
            task,
            "task.field_changed",
            {"custom_fields": {entry.field.name: True}},
        )
    return f"custom field {entry.field.name}"


ActionApplyHandler = Callable[[ActionContext, AutomationAction, int], Awaitable[str]]


async def execute_action(ctx: ActionContext, action: AutomationAction, index: int) -> str:
    """Resolve the registered action handler and run it."""
    from app.services.automation_registry import ACTION_SPECS

    kind = action.type
    spec = ACTION_SPECS.get(kind)
    if spec is None:
        if ctx.task is None:
            raise _ActionSkipped("Needs a task context.")
        raise _ActionSkipped(f"Unsupported action {kind!r}.")
    if spec.needs_task and ctx.task is None:
        raise _ActionSkipped("Needs a task context.")
    return await spec.apply(ctx, action, index)


_execute_action = execute_action
