"""Task assignees (E17): the join-table helpers and assignee subresource writes.

``Task.assignee_id`` stays the primary assignee for backward compatibility;
``task_assignee`` holds the full set with an ``is_primary`` marker that must
mirror it. Every mutation here keeps that invariant: a non-empty set always has
exactly one primary, an empty set has none, and ``Task.assignee_id`` equals the
primary row's user id.

The PATCH integration is split into plan (validate everything, mutate nothing)
and apply (write rows inside the caller's transaction), matching the task
mutation service's validation/apply phases. The three subresource writers
(add/remove/make-primary) are idempotent convenience endpoints: they take the
task row lock and bump the task version so a concurrent version-checked PATCH
cannot silently clobber them.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found, validation_error
from app.models import Project, ProjectMember, Task, TaskAssignee, User, WorkspaceMember
from app.schemas.tasks import TaskAssigneeRead, TaskCreate
from app.schemas.users import user_ref
from app.services.authz import project_role_from
from app.services.notifications import notify_assignees
from app.services.tasks.activity import _record, publish_activity_row
from app.services.tasks.core import (
    _eligible_user,
    _lock_task,
    _recheck_live,
    _require_role,
    resolve_task,
)


@dataclass(frozen=True, slots=True)
class AssigneeSet:
    """A validated assignee set: sorted ids plus its primary (or none)."""

    user_ids: tuple[int, ...]
    primary_id: int | None


@dataclass(frozen=True, slots=True)
class AssigneePatchPlan:
    """Before/after state of a PATCH assignee change (nothing written yet)."""

    old_ids: tuple[int, ...]
    old_primary: int | None
    wanted: AssigneeSet


def _dedupe(user_ids: Iterable[int]) -> list[int]:
    seen: set[int] = set()
    ordered: list[int] = []
    for user_id in user_ids:
        if user_id not in seen:
            seen.add(user_id)
            ordered.append(user_id)
    return ordered


async def _task_assignee_ids(db: AsyncSession, task_id: int) -> list[int]:
    """Assignee user ids of one task, ascending (the deterministic order)."""
    rows = await db.scalars(
        select(TaskAssignee.user_id)
        .where(TaskAssignee.task_id == task_id)
        .order_by(TaskAssignee.user_id)
    )
    return [int(user_id) for user_id in rows.all()]


async def _assignee_reads_by_task(
    db: AsyncSession, task_ids: Sequence[int]
) -> dict[int, list[TaskAssigneeRead]]:
    """Embedded assignee summaries per task: primary first, then by name."""
    if not task_ids:
        return {}
    rows = await db.execute(
        select(TaskAssignee.task_id, TaskAssignee.is_primary, User)
        .join(User, User.id == TaskAssignee.user_id)
        .where(TaskAssignee.task_id.in_(task_ids))
        .order_by(
            TaskAssignee.task_id,
            TaskAssignee.is_primary.desc(),
            User.display_name,
            User.id,
        )
    )
    grouped: dict[int, list[TaskAssigneeRead]] = {}
    for task_id, is_primary, assignee in rows.all():
        grouped.setdefault(int(task_id), []).append(
            TaskAssigneeRead(user=user_ref(assignee), is_primary=bool(is_primary))
        )
    return grouped


async def _eligible_users(
    db: AsyncSession, project: Project, user_ids: Iterable[int], field: str
) -> None:
    """One batched project-access check for a set of candidate assignees.

    Mirrors ``effective_project_role`` (instance admin -> owner, workspace
    owner/admin -> admin, else the project membership role) with three queries
    instead of one per user, so a long ``assignees[]`` cannot fan out into
    unbounded lookups.
    """
    ids = set(user_ids)
    if not ids:
        return
    users = {
        user.id: user for user in (await db.scalars(select(User).where(User.id.in_(ids)))).all()
    }
    workspace_roles = dict(
        (
            await db.execute(
                select(WorkspaceMember.user_id, WorkspaceMember.role).where(
                    WorkspaceMember.workspace_id == project.workspace_id,
                    WorkspaceMember.user_id.in_(ids),
                )
            )
        ).all()
    )
    project_roles = dict(
        (
            await db.execute(
                select(ProjectMember.user_id, ProjectMember.role).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.user_id.in_(ids),
                )
            )
        ).all()
    )
    invalid = [
        user_id
        for user_id in sorted(ids)
        if (target := users.get(user_id)) is None
        or project_role_from(
            workspace_roles.get(user_id),
            project_roles.get(user_id),
            is_instance_admin=target.is_instance_admin,
        )
        is None
    ]
    if invalid:
        raise validation_error(
            "not_project_member",
            "The user does not have access to this project.",
            field,
            "Only users with access to this project can be assigned or watch its tasks.",
        )


async def _resolve_assignee_set(
    db: AsyncSession,
    project: Project,
    *,
    user_ids: Iterable[int],
    primary_id: int | None,
    field: str = "assignees",
    already_assigned: Iterable[int] = (),
) -> AssigneeSet:
    """Validate a proposed set: dedupe, project access, primary membership.

    ``already_assigned`` ids are preserved without re-validation: a task may
    legitimately carry an assignee who has since lost project access (imported
    projects, removed members), and an unrelated assignee edit must not turn
    that into a 422. Only newly added users must have access.
    """
    ids = tuple(sorted(_dedupe(user_ids)))
    if primary_id is not None and primary_id not in ids:
        raise validation_error(
            "assignee_not_in_assignees",
            "The primary assignee must be one of the assignees.",
            field,
            "Send an assignee_id that appears in assignees, or omit it.",
        )
    preserved = set(already_assigned)
    newly_assigned = (user_id for user_id in ids if user_id not in preserved)
    await _eligible_users(db, project, newly_assigned, field)
    if not ids:
        primary_id = None
    elif primary_id is None:
        primary_id = ids[0]
    return AssigneeSet(user_ids=ids, primary_id=primary_id)


async def _plan_create_assignees(
    db: AsyncSession, project: Project, payload: TaskCreate
) -> AssigneeSet:
    """The validated assignee set of a new task (assignees[] wins over the FK)."""
    if payload.assignees is None:
        ids = [payload.assignee_id] if payload.assignee_id is not None else []
        primary = payload.assignee_id
    else:
        ids = list(payload.assignees)
        primary = payload.assignee_id
        if primary is not None and primary not in ids:
            # Create is forgiving: the legacy field wins and joins the set.
            ids.append(primary)
    # Keep the legacy field name in validation errors when it was the input.
    field = "assignees" if payload.assignees is not None else "assignee_id"
    return await _resolve_assignee_set(db, project, user_ids=ids, primary_id=primary, field=field)


async def _insert_task_assignees(db: AsyncSession, task: Task, wanted: AssigneeSet) -> None:
    """Persist a new task's assignee rows (call after the task row has an id)."""
    if wanted.user_ids:
        await db.execute(
            pg_insert(TaskAssignee).values(
                [
                    {
                        "task_id": task.id,
                        "user_id": user_id,
                        "is_primary": user_id == wanted.primary_id,
                    }
                    for user_id in wanted.user_ids
                ]
            )
        )
    task.assignee_id = wanted.primary_id
    await db.flush()


async def _plan_patch_assignees(
    db: AsyncSession, project: Project, task: Task, data: dict[str, Any]
) -> AssigneePatchPlan | None:
    """Validate a PATCH's assignee fields without mutating anything.

    Rules: ``assignees`` replaces the set; ``assignee_id`` selects the primary
    and must be in an explicit set; without ``assignees``, a non-null
    ``assignee_id`` is added to the set and a null one clears every assignee
    (the legacy unassign semantics).
    """
    if "assignees" not in data and "assignee_id" not in data:
        return None
    old_ids = tuple(await _task_assignee_ids(db, task.id))
    old_primary = task.assignee_id
    if "assignees" in data:
        raw = data["assignees"]
        ids = [int(user_id) for user_id in raw] if isinstance(raw, list) else []
        if "assignee_id" in data:
            raw_primary = data["assignee_id"]
            primary = int(raw_primary) if raw_primary is not None else None
            if primary is not None and primary not in ids:
                raise validation_error(
                    "assignee_not_in_assignees",
                    "The primary assignee must be one of the assignees.",
                    "assignee_id",
                    "Send an assignee_id that appears in assignees, or omit it.",
                )
        else:
            primary = old_primary if old_primary in ids else None
    else:
        raw_primary = data["assignee_id"]
        primary = int(raw_primary) if raw_primary is not None else None
        if primary is None:
            ids = []
        else:
            ids = list(old_ids)
            if primary not in ids:
                ids.append(primary)
    field = "assignees" if "assignees" in data else "assignee_id"
    wanted = await _resolve_assignee_set(
        db,
        project,
        user_ids=ids,
        primary_id=primary,
        field=field,
        already_assigned=old_ids,
    )
    return AssigneePatchPlan(old_ids=old_ids, old_primary=old_primary, wanted=wanted)


async def _write_task_assignees(db: AsyncSession, task: Task, wanted: AssigneeSet) -> None:
    """Replace the task's assignee rows and mirror the primary on the FK.

    The primary marker is cleared before it is set again: the partial unique
    index would otherwise reject the transient two-primary state.
    """
    task_id = task.id
    current = set(await _task_assignee_ids(db, task_id))
    target = set(wanted.user_ids)
    if current == target and task.assignee_id == wanted.primary_id:
        return
    if not target:
        await db.execute(delete(TaskAssignee).where(TaskAssignee.task_id == task_id))
    else:
        removed = current - target
        if removed:
            await db.execute(
                delete(TaskAssignee).where(
                    TaskAssignee.task_id == task_id,
                    TaskAssignee.user_id.in_(removed),
                )
            )
        added = target - current
        if added:
            await db.execute(
                pg_insert(TaskAssignee)
                .values(
                    [
                        {"task_id": task_id, "user_id": user_id, "is_primary": False}
                        for user_id in sorted(added)
                    ]
                )
                .on_conflict_do_nothing(index_elements=["task_id", "user_id"])
            )
    await _set_primary_row(db, task, wanted.primary_id)
    await db.flush()


async def _set_primary_row(db: AsyncSession, task: Task, user_id: int | None) -> None:
    # Clear first: the partial unique index rejects two primary rows even
    # transiently inside one transaction.
    await db.execute(
        update(TaskAssignee)
        .where(TaskAssignee.task_id == task.id, TaskAssignee.is_primary.is_(True))
        .values(is_primary=False)
    )
    if user_id is not None:
        await db.execute(
            update(TaskAssignee)
            .where(TaskAssignee.task_id == task.id, TaskAssignee.user_id == user_id)
            .values(is_primary=True)
        )
    task.assignee_id = user_id


async def _copy_task_assignees(db: AsyncSession, source_task_id: int, target_task_id: int) -> None:
    """Copy every assignee (and the primary marker) from one task to another."""
    rows = (
        await db.execute(
            select(TaskAssignee.user_id, TaskAssignee.is_primary).where(
                TaskAssignee.task_id == source_task_id
            )
        )
    ).all()
    if not rows:
        return
    await db.execute(
        pg_insert(TaskAssignee).values(
            [
                {"task_id": target_task_id, "user_id": user_id, "is_primary": is_primary}
                for user_id, is_primary in rows
            ]
        )
    )


# ---------------------------------------------------------------------------
# Assignee subresource writers (add / remove / make primary)
# ---------------------------------------------------------------------------


async def _locked_task(db: AsyncSession, user: User, task_id: int) -> tuple[Task, Project]:
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    return task, project


async def add_task_assignee(db: AsyncSession, user: User, task_id: int, user_id: int) -> None:
    """Add one assignee (member+); the first assignee becomes primary.

    Idempotent: an existing assignment is a no-op with no activity and no
    version bump.
    """
    task, project = await _locked_task(db, user, task_id)
    # Idempotent no-op first: a repeat PUT for someone who has since lost
    # access must still answer 204, not 422.
    existing = await db.get(TaskAssignee, (task.id, user_id))
    if existing is not None:
        return None
    await _eligible_user(db, project, user_id, "user_id")
    db.add(TaskAssignee(task_id=task.id, user_id=user_id, is_primary=False))
    await db.flush()
    primary = task.assignee_id
    if primary is None:
        await _set_primary_row(db, task, user_id)
        primary = user_id
    task.version += 1
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.assignee_added",
        changes={"user_id": user_id, "primary_id": primary},
    )
    await notify_assignees(
        db,
        task=task,
        project=project,
        actor=user,
        user_ids=[user_id],
        activity_id=row.id,
    )
    await db.commit()
    await publish_activity_row(db, row)
    return None


async def remove_task_assignee(db: AsyncSession, user: User, task_id: int, user_id: int) -> None:
    """Remove one assignee (member+); removing the primary promotes the next id.

    Idempotent: an absent assignment is a no-op.
    """
    task, _project = await _locked_task(db, user, task_id)
    row = await db.get(TaskAssignee, (task.id, user_id))
    if row is None:
        return None
    was_primary = bool(row.is_primary)
    await db.delete(row)
    await db.flush()
    new_primary = task.assignee_id
    if was_primary:
        new_primary = await db.scalar(
            select(func.min(TaskAssignee.user_id)).where(TaskAssignee.task_id == task.id)
        )
        await _set_primary_row(db, task, new_primary)
    task.version += 1
    activity_row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.assignee_removed",
        changes={"user_id": user_id, "primary_id": new_primary},
    )
    await db.commit()
    await publish_activity_row(db, activity_row)
    return None


async def set_primary_assignee(db: AsyncSession, user: User, task_id: int, user_id: int) -> None:
    """Mark an existing assignee as primary (member+); idempotent."""
    task, _project = await _locked_task(db, user, task_id)
    row = await db.get(TaskAssignee, (task.id, user_id))
    if row is None:
        raise not_found("Assignee")
    if task.assignee_id == user_id and row.is_primary:
        return None
    previous = task.assignee_id
    await _set_primary_row(db, task, user_id)
    task.version += 1
    activity_row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.assignee_primary_changed",
        changes={"from_user_id": previous, "to_user_id": user_id},
    )
    await db.commit()
    await publish_activity_row(db, activity_row)
    return None
