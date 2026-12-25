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
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import (
    Date,
    Integer,
    and_,
    case,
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
    AutomationRule,
    AutomationRun,
    Project,
    SchedulerJob,
    Task,
    TaskStatus,
    User,
    Workspace,
    utcnow,
)
from app.schemas.automations import AutomationAction
from app.services.authz import (
    effective_project_role,
    has_role,
    workspace_role_for,
)
from app.services.automation_actions import ActionContext, _ActionSkipped, execute_action
from app.services.automations import (
    DEFAULT_DUE_WITHIN_DAYS,
    DEFAULT_SCHEDULE_INTERVAL_MINUTES,
    MAX_RUN_DEPTH,
    MAX_RUNS_PER_RULE_PER_MINUTE,
    SCAN_LIMIT,
    evaluate_conditions,
    snapshot_from_task,
)
from app.services.tasks.activity import publish_activity_row
from app.services.tasks.core import _lock_task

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
    ctx = ActionContext(db=db, rule=rule, run=run, task=task, project=project, actor=actor)
    results: list[dict[str, object]] = []
    executed = 0
    failure: str | None = None
    for index, raw in enumerate(rule.actions or []):
        try:
            action = AutomationAction.model_validate(raw)
            detail = await execute_action(ctx, action, index)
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
