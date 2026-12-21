"""Automation execution engine: event collection, scans and action runs.

The pieces:

* AutomationEventCollector subscribes to the committed activity bus (next to
  the WebSocket manager and the webhook outbox). It maps activity verbs to
  triggers, matches enabled project/workspace rules, and inserts one pending
  AutomationRun per rule/event. The unique dedupe key makes a replayed event
  a no-op; the automation_depth on the event drops chains past MAX_RUN_DEPTH
  and a per-rule minute cap stops storms.
* scan_automation_triggers runs on the scheduler tick and enqueues the
  time-based triggers (scheduled interval, due soon, overdue) with their own
  idempotent dedupe keys.
* handle_automation_run is the automation.run scheduler job handler. It
  claims one pending run, re-validates the rule and task, resolves the actor
  the rule runs as, evaluates conditions, applies actions in order inside one
  transaction and records per-action outcomes, duration and error. Actions
  reuse the task engine's flush-level helpers (no nested commits), and every
  activity they write carries depth + 1 for loop prevention.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime, timedelta
from typing import cast

from sqlalchemy import (
    Date,
    Integer,
    and_,
    case,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.activity import record_activity
from app.config import Settings
from app.errors import AppError
from app.events import AUTOMATION_DEPTH_KEY, ActivityEvent
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    AutomationRule,
    AutomationRun,
    Board,
    Comment,
    Project,
    SchedulerJob,
    Tag,
    Task,
    TaskAssignee,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    User,
    WebhookDelivery,
    WebhookSubscription,
    Workspace,
    utcnow,
)
from app.schemas.automations import AutomationAction
from app.schemas.tasks import TaskCreate
from app.services.authz import (
    effective_project_role,
    has_role,
    workspace_role_for,
)
from app.services.automations import (
    DEFAULT_DUE_WITHIN_DAYS,
    DEFAULT_SCHEDULE_INTERVAL_MINUTES,
    MAX_RUN_DEPTH,
    MAX_RUNS_PER_RULE_PER_MINUTE,
    SCAN_LIMIT,
    _invalid,
    evaluate_conditions,
    snapshot_from_task,
)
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
from app.services.tasks.activity import publish_activity_row
from app.services.tasks.core import _eligible_user, _lock_task, _validate_status
from app.services.tasks.dependencies import _transition_with_dependencies
from app.services.tasks.materialize import _complete_task_recurrence
from app.services.tasks.mutations import _create_task_flush
from app.services.tasks.positions import _column_locks, _compute_position_key

logger = logging.getLogger("dispatch.automation_engine")

#: Bounded pages per scan tick. Progress is durable through the anti-join, so
#: this bounds work per tick without ever starving later rows.
MAX_SCAN_PAGES = 20

__all__ = [
    "AutomationEventCollector",
    "enqueue_for_activity",
    "handle_automation_run",
    "scan_automation_triggers",
    "triggers_for_event",
]

#: Activity verbs that mean "the task changed" for task.updated rules.
_UPDATE_VERBS = frozenset(
    {
        "task.field_changed",
        "task.tag_added",
        "task.tag_removed",
        "task.watcher_added",
        "task.watcher_removed",
        "task.assignee_added",
        "task.assignee_removed",
        "task.assignee_primary_changed",
        "task.relation_added",
        "task.relation_removed",
        "task.unblocked",
        "task.recurrence_changed",
        "task.recurrence_removed",
        "task.restored",
    }
)


def triggers_for_event(event: ActivityEvent) -> tuple[str, ...]:
    """Map one committed activity verb to the triggers it fires."""
    if event.verb == "task.created":
        return ("task.created",)
    if event.verb == "task.moved":
        return ("task.status_changed",)
    if event.verb == "comment.added":
        return ("comment.added",)
    if event.verb in _UPDATE_VERBS:
        triggers = ["task.updated"]
        if event.verb == "task.field_changed" and event.changes and "status_id" in event.changes:
            triggers.append("task.status_changed")
        return tuple(triggers)
    return ()


async def _storm_exceeded(db: AsyncSession, rule_id: int, *, now: datetime) -> bool:
    count = await db.scalar(
        select(func.count())
        .select_from(AutomationRun)
        .where(
            AutomationRun.rule_id == rule_id,
            AutomationRun.created_at >= now - timedelta(minutes=1),
        )
    )
    return (count or 0) >= MAX_RUNS_PER_RULE_PER_MINUTE


async def _enqueue_run(
    db: AsyncSession,
    rule: AutomationRule,
    *,
    trigger: str,
    source: str,
    activity_id: int | None,
    task_id: int | None,
    depth: int,
    dedupe_key: str | None,
    scheduled_for: datetime | None = None,
    now: datetime | None = None,
) -> int | None:
    """Insert a pending run and its scheduler job, idempotently."""
    moment = now if now is not None else utcnow()
    if await _storm_exceeded(db, rule.id, now=moment):
        logger.warning(
            "automation rule %s exceeded %s runs/minute; skipping",
            rule.id,
            MAX_RUNS_PER_RULE_PER_MINUTE,
        )
        return None
    statement = pg_insert(AutomationRun).values(
        rule_id=rule.id,
        rule_version=rule.version,
        trigger=trigger,
        source=source,
        activity_id=activity_id,
        task_id=task_id,
        actor_id=None,
        depth=depth,
        attempt=0,
        status="pending",
        dedupe_key=dedupe_key,
        scheduled_for=scheduled_for,
        actions=[],
    )
    if dedupe_key is not None:
        statement = statement.on_conflict_do_nothing(index_elements=["dedupe_key"])
    run_id = await db.scalar(statement.returning(AutomationRun.id))
    if run_id is None:
        return None
    await db.execute(
        pg_insert(SchedulerJob)
        .values(
            kind="automation.run",
            status="pending",
            run_at=moment,
            payload={"run_id": int(run_id)},
            idempotency_key=f"automation.run:{int(run_id)}:0",
            attempts=0,
            max_attempts=3,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
    )
    return int(run_id)


async def enqueue_for_activity(db: AsyncSession, event: ActivityEvent) -> int:
    """Fan one committed activity event out into pending rule runs."""
    if event.automation_depth >= MAX_RUN_DEPTH or event.project_id is None:
        return 0
    project = await db.get(Project, event.project_id)
    if project is None or project.deleted_at is not None:
        return 0
    triggers = triggers_for_event(event)
    if not triggers:
        return 0
    rules = (
        await db.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.is_enabled.is_(True),
                AutomationRule.trigger.in_(triggers),
                or_(
                    AutomationRule.project_id == project.id,
                    and_(
                        AutomationRule.project_id.is_(None),
                        AutomationRule.workspace_id == project.workspace_id,
                    ),
                ),
            )
            .order_by(AutomationRule.id)
        )
    ).all()
    enqueued = 0
    for rule in rules:
        run_id = await _enqueue_run(
            db,
            rule,
            trigger=cast(str, rule.trigger),
            source="activity",
            activity_id=event.activity_id,
            task_id=event.task_id,
            depth=event.automation_depth,
            dedupe_key=f"activity:{rule.id}:{event.activity_id}",
        )
        if run_id is not None:
            enqueued += 1
    if enqueued:
        await db.commit()
    return enqueued


class AutomationEventCollector:
    """Event-bus subscriber mirroring the webhook outbox wiring."""

    def __init__(
        self, session_factory: Callable[[], async_sessionmaker[AsyncSession] | None]
    ) -> None:
        self._session_factory = session_factory

    async def __call__(self, event: ActivityEvent) -> None:
        factory = self._session_factory()
        if factory is None:
            return
        async with factory() as db:
            try:
                await enqueue_for_activity(db, event)
            except Exception:  # noqa: BLE001 - a bad enqueue must not break the publisher
                logger.exception("automation event enqueue failed")
                await db.rollback()


# --- scheduler scans ----------------------------------------------------------


async def _scan_scheduled(db: AsyncSession, *, now: datetime, page_size: int = SCAN_LIMIT) -> int:
    """Enqueue due scheduled runs with last_triggered_at as the progress cursor.

    Only rules whose interval has elapsed are selected, and a processed rule
    stamps last_triggered_at, so each page moves forward instead of re-reading
    the same first rows forever.
    """
    interval_expr = func.greatest(
        15,
        func.coalesce(
            sql_cast(AutomationRule.trigger_config["interval_minutes"].astext, Integer),
            DEFAULT_SCHEDULE_INTERVAL_MINUTES,
        ),
    )
    # last_triggered_at is the durable progress marker: a processed rule drops
    # out of the predicate, so the LIMIT page always advances instead of
    # re-reading the same first rows forever.
    stale = or_(
        AutomationRule.last_triggered_at.is_(None),
        func.extract("epoch", literal(now) - AutomationRule.last_triggered_at)
        >= interval_expr * 60,
    )
    enqueued = 0
    for _ in range(MAX_SCAN_PAGES):
        rules = (
            await db.scalars(
                select(AutomationRule)
                .join(Workspace, Workspace.id == AutomationRule.workspace_id)
                .outerjoin(Project, Project.id == AutomationRule.project_id)
                .where(
                    AutomationRule.is_enabled.is_(True),
                    AutomationRule.trigger == "scheduled",
                    Workspace.deleted_at.is_(None),
                    or_(
                        AutomationRule.project_id.is_(None),
                        Project.deleted_at.is_(None),
                    ),
                    stale,
                )
                .order_by(AutomationRule.id)
                .limit(page_size)
            )
        ).all()
        if not rules:
            break
        page_enqueued = 0
        for rule in rules:
            config = dict(rule.trigger_config or {})
            raw_interval = config.get("interval_minutes")
            interval = (
                int(str(raw_interval))
                if raw_interval is not None
                else DEFAULT_SCHEDULE_INTERVAL_MINUTES
            )
            interval = max(15, interval)
            bucket = int(now.timestamp() // (interval * 60))
            run_id = await _enqueue_run(
                db,
                rule,
                trigger="scheduled",
                source="scheduler",
                activity_id=None,
                task_id=None,
                depth=0,
                dedupe_key=f"schedule:{rule.id}:{bucket}",
                scheduled_for=now,
                now=now,
            )
            if run_id is not None:
                rule.last_triggered_at = now
                page_enqueued += 1
        enqueued += page_enqueued
        if page_enqueued == 0:
            break
    return enqueued


async def _scan_due(db: AsyncSession, *, now: datetime, page_size: int = SCAN_LIMIT) -> int:
    """Enqueue due-soon/overdue runs, paging over untriggered (task, rule) pairs.

    The anti-join on the exact dedupe key is the progress ledger: once a pair
    has a run it stops being selected, so the next page is always new work and
    rows past any page boundary are reached on the next iteration.
    """
    today = now.date()
    window_expr = func.greatest(
        1,
        func.coalesce(
            sql_cast(AutomationRule.trigger_config["due_within_days"].astext, Integer),
            DEFAULT_DUE_WITHIN_DAYS,
        ),
    )
    kind_expr = case((AutomationRule.trigger == "task.due_soon", "due_soon"), else_="overdue")
    key_expr = func.concat(
        "due:",
        AutomationRule.id,
        ":",
        Task.id,
        ":",
        kind_expr,
        ":",
        func.to_char(Task.due_date, "YYYY-MM-DD"),
    )
    eligibility = or_(
        and_(
            AutomationRule.trigger == "task.due_soon",
            Task.due_date >= today,
            Task.due_date <= sql_cast(literal(today), Date) + window_expr,
        ),
        and_(AutomationRule.trigger == "task.overdue", Task.due_date < today),
    )
    enqueued = 0
    for _ in range(MAX_SCAN_PAGES):
        rows = (
            await db.execute(
                select(Task.id, Task.due_date, AutomationRule)
                .join(
                    AutomationRule,
                    or_(
                        AutomationRule.project_id == Task.project_id,
                        and_(
                            AutomationRule.project_id.is_(None),
                            AutomationRule.workspace_id == Task.workspace_id,
                        ),
                    ),
                )
                .join(Project, Project.id == Task.project_id)
                .join(Workspace, Workspace.id == Project.workspace_id)
                .join(TaskStatus, TaskStatus.id == Task.status_id)
                .where(
                    AutomationRule.is_enabled.is_(True),
                    Task.due_date.is_not(None),
                    Task.deleted_at.is_(None),
                    Task.completed_at.is_(None),
                    TaskStatus.category != "done",
                    Project.deleted_at.is_(None),
                    Workspace.deleted_at.is_(None),
                    eligibility,
                    ~exists(select(1).where(AutomationRun.dedupe_key == key_expr)),
                )
                .order_by(Task.due_date, Task.id, AutomationRule.id)
                .limit(page_size)
            )
        ).all()
        if not rows:
            break
        page_enqueued = 0
        for task_id, due_date, rule in rows:
            if due_date is None:  # pragma: no cover - filtered above
                continue
            config = dict(rule.trigger_config or {})
            raw_window = config.get("due_within_days")
            window = int(str(raw_window)) if raw_window is not None else DEFAULT_DUE_WITHIN_DAYS
            kind: str | None = None
            if rule.trigger == "task.due_soon" and today <= due_date <= today + timedelta(
                days=window
            ):
                kind = "due_soon"
            elif rule.trigger == "task.overdue" and due_date < today:
                kind = "overdue"
            if kind is None:
                continue
            run_id = await _enqueue_run(
                db,
                rule,
                trigger=cast(str, rule.trigger),
                source="scheduler",
                activity_id=None,
                task_id=int(task_id),
                depth=0,
                dedupe_key=f"due:{rule.id}:{task_id}:{kind}:{due_date.isoformat()}",
                scheduled_for=now,
                now=now,
            )
            if run_id is not None:
                page_enqueued += 1
        enqueued += page_enqueued
        if page_enqueued == 0:
            break
    return enqueued


async def scan_automation_triggers(
    db: AsyncSession, settings: Settings | None = None, *, now: datetime | None = None
) -> int:
    """Enqueue time-based triggers; called once per scheduler tick."""
    moment = now if now is not None else utcnow()
    scheduled = await _scan_scheduled(db, now=moment)
    due = await _scan_due(db, now=moment)
    await db.commit()
    return scheduled + due


# --- action execution ---------------------------------------------------------


class _ActionSkipped(Exception):
    """A validated action cannot apply to this run's context (not an error)."""


@dataclass(slots=True)
class _ActionContext:
    db: AsyncSession
    rule: AutomationRule
    run: AutomationRun
    task: Task | None
    project: Project | None
    actor: User | None
    activities: list[ActivityEventRow] = dataclass_field(default_factory=list)


def _require_task(ctx: _ActionContext) -> Task:
    if ctx.task is None:
        raise _ActionSkipped("Needs a task context.")
    return ctx.task


def _require_project(ctx: _ActionContext) -> Project:
    if ctx.project is None:
        raise _ActionSkipped("Needs a project context.")
    return ctx.project


async def _record_action_activity(
    ctx: _ActionContext,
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


async def _execute_action(ctx: _ActionContext, action: AutomationAction, index: int) -> str:
    db = ctx.db
    kind = action.type
    if ctx.task is None and kind not in ("create_task", "call_webhook"):
        raise _ActionSkipped("Needs a task context.")
    if kind == "create_task" and action.subtask and ctx.task is None:
        raise _ActionSkipped("A subtask action needs a parent task.")

    if kind in ("assign", "add_assignee"):
        task = _require_task(ctx)
        project = _require_project(ctx)
        if action.user_id is None:  # pragma: no cover - validated on save
            raise _invalid(f"actions.{index}.user_id", "Choose a user.")
        user = await _eligible_user(db, project, action.user_id, f"actions.{index}.user_id")
        if kind == "assign":
            await db.execute(delete(TaskAssignee).where(TaskAssignee.task_id == task.id))
            db.add(TaskAssignee(task_id=task.id, user_id=user.id, is_primary=True))
            task.assignee_id = user.id
        else:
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

    if kind == "set_status":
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

    if kind == "set_priority":
        task = _require_task(ctx)
        if action.priority is None:  # pragma: no cover - validated on save
            raise _invalid(f"actions.{index}.priority", "Choose a priority.")
        task.priority = action.priority
        task.version += 1
        await _record_action_activity(
            ctx, task, "task.field_changed", {"priority": {"to": action.priority}}
        )
        return f"priority {action.priority}"

    if kind in ("set_due_date", "set_start_date"):
        task = _require_task(ctx)
        value = _action_date(action)
        if kind == "set_due_date":
            task.due_date = value
            field_name = "due_date"
        else:
            task.start_date = value
            field_name = "start_date"
        task.version += 1
        await _record_action_activity(
            ctx,
            task,
            "task.field_changed",
            {field_name: {"to": value.isoformat()}},
        )
        return f"{field_name} {value.isoformat()}"

    if kind in ("add_tags", "remove_tags"):
        task = _require_task(ctx)
        tag_ids = action.tag_ids or []
        for tag_id in tag_ids:
            tag = await db.get(Tag, tag_id)
            if tag is None or tag.workspace_id != task.workspace_id:
                raise _invalid(
                    f"actions.{index}.tag_ids",
                    "That tag does not belong to this workspace.",
                )
            if kind == "add_tags":
                await db.execute(
                    pg_insert(TaskTag)
                    .values(task_id=task.id, tag_id=tag_id)
                    .on_conflict_do_nothing()
                )
            else:
                await db.execute(
                    delete(TaskTag).where(TaskTag.task_id == task.id, TaskTag.tag_id == tag_id)
                )
        tag_changes: list[int] = []
        for tag_id in tag_ids:
            if kind == "add_tags":
                result = await db.execute(
                    pg_insert(TaskTag)
                    .values(task_id=task.id, tag_id=tag_id)
                    .on_conflict_do_nothing()
                )
            else:
                result = await db.execute(
                    delete(TaskTag).where(TaskTag.task_id == task.id, TaskTag.tag_id == tag_id)
                )
            if int(getattr(result, "rowcount", 0) or 0) > 0:
                tag_changes.append(tag_id)
        if tag_changes:
            task.version += 1
            verb = "task.tag_added" if kind == "add_tags" else "task.tag_removed"
            for tag_id in tag_changes:
                # One row per tag, matching the normal taxonomy writer.
                await _record_action_activity(ctx, task, verb, {"tag_id": tag_id})
        return f"{'added' if kind == 'add_tags' else 'removed'} {len(tag_changes)} tag(s)"

    if kind == "add_watcher":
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

    if kind == "add_comment":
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

    if kind == "notify":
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
            users = [
                user for user in users if await user_can_access_project(db, user, task.project_id)
            ]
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

    if kind == "create_task":
        project = _require_project(ctx)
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

    if kind == "call_webhook":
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

    if kind == "set_board":
        task = _require_task(ctx)
        if action.board_id is None:  # pragma: no cover - validated on save
            raise _invalid(f"actions.{index}.board_id", "Choose a board.")
        board = await db.get(Board, action.board_id)
        if board is None or board.project_id != task.project_id:
            raise _invalid(f"actions.{index}.board_id", "That board belongs to another project.")
        task.board_id = board.id
        task.version += 1
        await _record_action_activity(
            ctx, task, "task.field_changed", {"board_id": {"to": board.id}}
        )
        return f"board {board.id}"

    if kind == "set_custom_field":
        task = _require_task(ctx)
        project = _require_project(ctx)
        if not action.key or action.value is None:  # pragma: no cover - validated
            raise _invalid(f"actions.{index}.key", "Name the field and its value.")
        entry = next(
            (
                item
                for item in await enabled_fields(db, project.id)
                if item.field.name == action.key
            ),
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

    raise _ActionSkipped(f"Unsupported action {kind!r}.")


async def _resolve_run_actor(
    db: AsyncSession, rule: AutomationRule, project: Project | None
) -> User | None:
    """The user the rule acts as: configured run-as, else creator, if still able."""
    for candidate in (rule.run_as_user_id, rule.created_by_id):
        if candidate is None:
            continue
        user = await db.get(User, candidate)
        if user is None or user.is_disabled:
            continue
        if project is not None:
            role = await effective_project_role(db, user, project)
        else:
            role = await workspace_role_for(db, user, rule.workspace_id)
        if role is not None and has_role(role, "member"):
            return user
    return None


def _finish_run(
    run: AutomationRun,
    *,
    status: str,
    started: datetime,
    actions: list[dict[str, object]],
    error: str | None = None,
) -> None:
    finished = utcnow()
    run.status = status
    run.finished_at = finished
    run.duration_ms = max(0, int((finished - started).total_seconds() * 1000))
    run.actions = actions
    run.error = error


async def mark_run_dead_letter(db: AsyncSession, job: SchedulerJob) -> None:
    """Reconcile a dead-lettered automation.run job back to its run row.

    Registered by the scheduler: when a job exhausts its attempts the run
    must not stay pending forever. The run becomes dead_letter with the job's
    error so the run log shows the failure and an admin can retry it.
    """
    payload = dict(job.payload or {})
    try:
        run_id = int(str(payload["run_id"]))
    except KeyError, ValueError:  # pragma: no cover - malformed job
        return
    run = await db.scalar(select(AutomationRun).where(AutomationRun.id == run_id).with_for_update())
    if run is None or run.status not in ("pending", "running"):
        return
    # A concurrent admin retry may already have queued a newer job; the
    # dead-lettered job must not clobber that fresh attempt.
    latest_job_id = await db.scalar(
        select(SchedulerJob.id)
        .where(
            SchedulerJob.kind == "automation.run",
            SchedulerJob.payload["run_id"].astext == str(run.id),
        )
        .order_by(SchedulerJob.id.desc())
        .limit(1)
    )
    if latest_job_id is not None and int(latest_job_id) != job.id:
        return
    finished = utcnow()
    run.status = "dead_letter"
    run.error = (job.last_error or "scheduler job dead-lettered")[:2000]
    run.finished_at = finished
    if run.started_at is not None:
        run.duration_ms = max(0, int((finished - run.started_at).total_seconds() * 1000))
    rule = await db.get(AutomationRule, run.rule_id)
    if rule is not None:
        rule.last_run_at = finished


async def handle_automation_run(
    db: AsyncSession, job: SchedulerJob, settings: Settings | None = None
) -> None:
    """Execute one pending run; safe under scheduler retries."""
    payload = dict(job.payload or {})
    try:
        run_id = int(str(payload["run_id"]))
    except (KeyError, ValueError) as exc:
        raise RuntimeError("automation.run job without a valid run_id") from exc
    run = await db.scalar(select(AutomationRun).where(AutomationRun.id == run_id).with_for_update())
    if run is None or run.status != "pending":
        return
    started = utcnow()
    run.status = "running"
    run.started_at = started
    rule = await db.get(AutomationRule, run.rule_id)
    if rule is None:
        _finish_run(run, status="skipped", started=started, actions=[], error="rule deleted")
        await db.commit()
        return
    if not rule.is_enabled and run.source != "manual":
        _finish_run(run, status="skipped", started=started, actions=[], error="rule disabled")
        rule.last_run_at = run.finished_at
        await db.commit()
        return
    if run.depth > MAX_RUN_DEPTH:
        _finish_run(run, status="skipped", started=started, actions=[], error="depth limit")
        rule.last_run_at = run.finished_at
        await db.commit()
        return

    task = await db.get(Task, run.task_id) if run.task_id is not None else None
    if task is not None and task.deleted_at is None:
        # Row-lock the task for the whole run: actions then serialise against
        # user PATCH/move writers (which lock the same row first) and the
        # completed_at invariant is computed from fresh status categories.
        task = await _lock_task(db, task.id)
    if task is not None and task.deleted_at is not None:
        task = None
    project: Project | None = None
    if task is not None:
        project = await db.get(Project, task.project_id)
    elif rule.project_id is not None:
        project = await db.get(Project, rule.project_id)
    if project is not None and project.deleted_at is not None:
        project = None
    if rule.project_id is not None and (project is None or project.id != rule.project_id):
        _finish_run(
            run,
            status="skipped",
            started=started,
            actions=[],
            error="project unavailable",
        )
        rule.last_run_at = run.finished_at
        await db.commit()
        return

    actor = await _resolve_run_actor(db, rule, project)
    if actor is None:
        # Never fall back to system authority: a rule whose run-as user and
        # creator both lost member access is inert until an admin fixes it.
        _finish_run(
            run,
            status="skipped",
            started=started,
            actions=[],
            error=(
                "no eligible actor: the run-as user and the rule creator no "
                "longer have member access"
            ),
        )
        rule.last_run_at = run.finished_at
        await db.commit()
        return
    # Audit: the effective actor, not the manual requester.
    run.actor_id = actor.id

    if task is not None:
        snapshot = await snapshot_from_task(db, task)
        matched, _results = await evaluate_conditions(rule, snapshot)
        if not matched:
            _finish_run(
                run,
                status="skipped",
                started=started,
                actions=[],
                error="conditions not met",
            )
            rule.last_run_at = run.finished_at
            await db.commit()
            return
    elif rule.conditions and (rule.conditions.get("items") or []):
        _finish_run(
            run,
            status="skipped",
            started=started,
            actions=[],
            error="no task context for conditions",
        )
        rule.last_run_at = run.finished_at
        await db.commit()
        return

    # Every activity written from here on carries the next chain depth, so
    # the collector sees a rule reaction as depth + 1 and stops at the cap.
    db.info[AUTOMATION_DEPTH_KEY] = run.depth + 1
    ctx = _ActionContext(db=db, rule=rule, run=run, task=task, project=project, actor=actor)
    results: list[dict[str, object]] = []
    executed = 0
    failure: str | None = None
    for index, raw in enumerate(rule.actions or []):
        try:
            action = AutomationAction.model_validate(raw)
            detail = await _execute_action(ctx, action, index)
        except _ActionSkipped as exc:
            results.append(
                {
                    "index": index,
                    "type": str(raw.get("type")) if isinstance(raw, dict) else "unknown",
                    "status": "skipped",
                    "detail": str(exc),
                }
            )
        except AppError as exc:
            failure = exc.message
            results.append(
                {
                    "index": index,
                    "type": str(raw.get("type")) if isinstance(raw, dict) else "unknown",
                    "status": "failed",
                    "detail": exc.message,
                }
            )
            break
        except Exception as exc:  # noqa: BLE001 - one bad action is recorded, not fatal
            logger.exception("automation action %s of rule %s failed", index, rule.id)
            failure = f"{type(exc).__name__}: {exc}"[:500]
            results.append(
                {
                    "index": index,
                    "type": str(raw.get("type")) if isinstance(raw, dict) else "unknown",
                    "status": "failed",
                    "detail": failure,
                }
            )
            break
        else:
            results.append(
                {"index": index, "type": action.type, "status": "succeeded", "detail": detail}
            )
            executed += 1

    if executed or failure is not None:
        verb = "automation.rule_fired" if failure is None else "automation.rule_failed"
        row = await record_activity(
            db,
            workspace_id=rule.workspace_id,
            project_id=project.id if project is not None else rule.project_id,
            task_id=task.id if task is not None else None,
            actor_id=actor.id if actor is not None else None,
            verb=verb,
            changes={
                "rule_id": rule.id,
                "rule_name": rule.name,
                "actions": [str(item.get("type")) for item in results],
            },
        )
        ctx.activities.append(row)

    status = "failed" if failure is not None else ("succeeded" if executed else "skipped")
    _finish_run(
        run,
        status=status,
        started=started,
        actions=results,
        error=failure,
    )
    rule.last_run_at = run.finished_at
    await db.commit()
    for row in ctx.activities:
        await publish_activity_row(db, row)
        # Chain into the next rule generation explicitly: scheduler sessions
        # are not bound to the app's realtime bus, so the collector would
        # otherwise never see automation-written activities. Depth + 1 is the
        # loop guard, and the run dedupe key makes this safe even when the
        # same activity is also delivered through a bound bus.
        await enqueue_for_activity(
            db,
            ActivityEvent(
                activity_id=row.id,
                verb=row.verb,
                workspace_id=row.workspace_id,
                project_id=row.project_id,
                task_id=row.task_id,
                changes=row.changes,
                automation_depth=run.depth + 1,
            ),
        )
