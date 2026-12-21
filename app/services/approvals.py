"""Task approvals: request, decide, cancel and the pending-approvals list.

Approval is a task subresource with its own principals and its own optimistic
concurrency, but it deliberately shares two owners with the task engine:

* ``task.version`` is the concurrency token (a decision and a field edit
  cannot silently overwrite each other), and
* ``task.status_id``/``task.completed_at`` are never written here. Approval
  records sign-off; moving the task stays the status transition service's job.

Permissions: any project member may request; a listed approver (member+) may
decide; a project admin+ may decide as an override or cancel; the requester or
task creator may cancel. Invisible projects are 404 through resolve_task.
Every transition records one activity row (the approval history) and fans out
EAB-86 notifications through the same durable notification table.
"""

from __future__ import annotations

from typing import cast

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, forbidden, validation_error
from app.models import (
    Project,
    Task,
    TaskApproval,
    TaskApprovalApprover,
    User,
    utcnow,
)
from app.schemas.approvals import (
    ApprovalApproverRead,
    ApprovalCancel,
    ApprovalDecisionCreate,
    ApprovalListItemRead,
    ApprovalListState,
    ApprovalRequestCreate,
    TaskApprovalRead,
)
from app.schemas.common import Items
from app.schemas.users import user_ref
from app.services.approval_queries import load_approval
from app.services.authz import (
    effective_project_role,
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_id_select,
)
from app.services.notifications import notify_users, task_key, task_url_path
from app.services.task_queries import parse_user_filter
from app.services.tasks.activity import _record, publish_activity_row
from app.services.tasks.core import _check_version, _lock_task, _recheck_live, resolve_task
from app.vocabularies import ApprovalDecision, ApprovalPolicy, ApprovalState

__all__ = [
    "cancel_approval",
    "decide_approval",
    "get_approval",
    "list_approvals",
    "request_approval",
]

#: Decision -> recorded activity verb.
_DECISION_VERBS = {
    "approved": "task.approval_approved",
    "changes_requested": "task.approval_changes_requested",
    "rejected": "task.approval_rejected",
}

#: Decision -> human summary used in notification titles.
_DECISION_LABELS = {
    "approved": "approved",
    "changes_requested": "requested changes on",
    "rejected": "rejected",
}


async def _lock_for_write(
    db: AsyncSession,
    user: User,
    task_id: int,
    expected_version: int,
    *,
    minimum: str,
) -> tuple[Task, Project, str]:
    """Resolve, row-lock and version-check a task for an approval write."""
    task, project, role = await resolve_task(db, user, task_id)
    if not has_role(role, minimum):
        raise forbidden()
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, expected_version)
    return task, project, role


async def _approval_row(db: AsyncSession, task_id: int) -> TaskApproval | None:
    return await db.scalar(
        select(TaskApproval).where(TaskApproval.task_id == task_id).with_for_update()
    )


async def _approver_rows(
    db: AsyncSession, approval_id: int
) -> list[tuple[TaskApprovalApprover, User]]:
    rows = await db.execute(
        select(TaskApprovalApprover, User)
        .join(User, User.id == TaskApprovalApprover.user_id)
        .where(TaskApprovalApprover.approval_id == approval_id)
        .order_by(TaskApprovalApprover.user_id)
    )
    return list(rows.all())


async def _validate_approvers(
    db: AsyncSession, project: Project, approver_ids: list[int]
) -> list[User]:
    """Resolve the approver set, requiring active members of the project."""
    unique = list(dict.fromkeys(approver_ids))
    users = (await db.scalars(select(User).where(User.id.in_(unique)))).all()
    by_id = {target.id: target for target in users}
    resolved: list[User] = []
    for user_id in unique:
        target = by_id.get(user_id)
        role = (
            await effective_project_role(db, target, project)
            if target is not None and not target.is_disabled
            else None
        )
        if target is None or role is None or not has_role(role, "member"):
            raise validation_error(
                "not_project_member",
                "An approver does not have access to this project.",
                "approver_ids",
                "Every approver must be an active member of this project.",
            )
        resolved.append(target)
    return resolved


def _recompute_state(policy: str, decisions: list[str]) -> str:
    """Derive the approval state from all approver decisions."""
    if "rejected" in decisions:
        return "rejected"
    if "changes_requested" in decisions:
        return "changes_requested"
    if decisions and all(value == "approved" for value in decisions):
        return "approved"
    if policy == "any" and "approved" in decisions:
        return "approved"
    return "pending"


async def _notify_requested(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User,
    approvers: list[User],
    activity_id: int,
    note: str | None,
) -> None:
    recipients = [approver for approver in approvers if approver.id != actor.id]
    if not recipients:
        return
    key = task_key(project, task)
    await notify_users(
        db,
        recipients,
        type="approval_requested",
        title=f"{actor.display_name} requested your approval on {key}",
        body=note or task.title,
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=task_url_path(project, task),
        payload={
            "task_key": key,
            "task_title": task.title,
            "actor_name": actor.display_name,
            "approval_state": "pending",
        },
    )


async def _notify_decision(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User,
    requested_by_id: int | None,
    approvers: list[User],
    state: str,
    decision: str,
    activity_id: int,
    note: str | None,
) -> None:
    wanted: dict[int, User] = {}
    if requested_by_id is not None and requested_by_id != actor.id:
        requester = await db.get(User, requested_by_id)
        if requester is not None and not requester.is_disabled:
            wanted[requester.id] = requester
    if state != "pending":
        for approver in approvers:
            if approver.id != actor.id and not approver.is_disabled:
                wanted.setdefault(approver.id, approver)
    if not wanted:
        return
    key = task_key(project, task)
    await notify_users(
        db,
        list(wanted.values()),
        type="approval_decided",
        title=f"{actor.display_name} {_DECISION_LABELS[decision]} approval on {key}",
        body=note or task.title,
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=task_url_path(project, task),
        payload={
            "task_key": key,
            "task_title": task.title,
            "actor_name": actor.display_name,
            "approval_state": state,
            "decision": decision,
        },
    )


async def _notify_cancelled(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User,
    approvers: list[User],
    activity_id: int,
    note: str | None,
) -> None:
    recipients = [approver for approver in approvers if approver.id != actor.id]
    if not recipients:
        return
    key = task_key(project, task)
    await notify_users(
        db,
        recipients,
        type="approval_decided",
        title=f"{actor.display_name} cancelled approval on {key}",
        body=note or task.title,
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=task_url_path(project, task),
        payload={
            "task_key": key,
            "task_title": task.title,
            "actor_name": actor.display_name,
            "approval_state": "cancelled",
        },
    )


async def request_approval(
    db: AsyncSession, user: User, task_id: int, payload: ApprovalRequestCreate
) -> TaskApprovalRead:
    """Open (or re-open) approval on a task (project member+)."""
    task, project, role = await _lock_for_write(
        db, user, task_id, payload.expected_version, minimum="member"
    )
    approvers = await _validate_approvers(db, project, payload.approver_ids)
    row = await _approval_row(db, task.id)
    now = utcnow()
    if row is None:
        row = TaskApproval(
            task_id=task.id,
            state="pending",
            policy=payload.policy,
            round=1,
            requested_by_id=user.id,
            requested_at=now,
        )
        db.add(row)
        await db.flush()
    else:
        if row.state == "pending":
            raise conflict("approval_pending", "This task already has a pending approval request.")
        row.state = "pending"
        row.policy = payload.policy
        row.round += 1
        row.requested_by_id = user.id
        row.requested_at = now
        row.decided_by_id = None
        row.decided_at = None
        row.decision_note = None
        row.version += 1
        await db.execute(
            delete(TaskApprovalApprover).where(TaskApprovalApprover.approval_id == row.id)
        )
    for approver in approvers:
        db.add(TaskApprovalApprover(approval_id=row.id, user_id=approver.id))
    task.version += 1
    activity = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.approval_requested",
        changes={
            "action": "requested",
            "approval_state": "pending",
            "policy": row.policy,
            "approver_ids": [approver.id for approver in approvers],
            "note": payload.note,
            "round": row.round,
        },
    )
    await _notify_requested(
        db,
        task=task,
        project=project,
        actor=user,
        approvers=approvers,
        activity_id=activity.id,
        note=payload.note,
    )
    await db.commit()
    await publish_activity_row(db, activity)
    return await load_approval(db, task, user=user, role=role)


async def decide_approval(
    db: AsyncSession, user: User, task_id: int, payload: ApprovalDecisionCreate
) -> TaskApprovalRead:
    """Record a decision: a listed approver's vote or an admin+ override."""
    task, project, role = await _lock_for_write(
        db, user, task_id, payload.expected_version, minimum="viewer"
    )
    row = await _approval_row(db, task.id)
    if row is None or row.state != "pending":
        raise conflict("approval_not_pending", "This task has no pending approval request.")
    approvers = await _approver_rows(db, row.id)
    my_row = next((entry for entry, _ in approvers if entry.user_id == user.id), None)
    is_admin = has_role(role, "admin")
    if my_row is None and not is_admin:
        raise forbidden()
    if my_row is not None and not has_role(role, "member"):
        raise forbidden()
    now = utcnow()
    overridden = my_row is None
    if my_row is not None:
        if my_row.decision != "pending":
            raise conflict("approval_already_decided", "You already decided this approval.")
        my_row.decision = payload.decision
        my_row.decided_at = now
        my_row.decision_note = payload.note
        state = _recompute_state(row.policy, [str(entry.decision) for entry, _ in approvers])
    else:
        # Admin override: the request becomes terminal without rewriting the
        # approvers' own votes (their rows keep what they actually decided).
        state = payload.decision
    row.state = state
    if state != "pending":
        row.decided_by_id = user.id
        row.decided_at = now
        row.decision_note = payload.note
    row.version += 1
    task.version += 1
    verb = _DECISION_VERBS[payload.decision]
    activity = await _record(
        db,
        task,
        actor_id=user.id,
        verb=verb,
        changes={
            "action": payload.decision,
            "approval_state": state,
            "policy": row.policy,
            "approver_ids": [entry.user_id for entry, _ in approvers],
            "note": payload.note,
            "decision": payload.decision,
            "override": overridden,
        },
    )
    await _notify_decision(
        db,
        task=task,
        project=project,
        actor=user,
        requested_by_id=row.requested_by_id,
        approvers=[entry for _, entry in approvers],
        state=state,
        decision=payload.decision,
        activity_id=activity.id,
        note=payload.note,
    )
    await db.commit()
    await publish_activity_row(db, activity)
    return await load_approval(db, task, user=user, role=role)


async def cancel_approval(
    db: AsyncSession, user: User, task_id: int, payload: ApprovalCancel
) -> TaskApprovalRead:
    """Cancel a pending request (requester, task creator or project admin+)."""
    task, project, role = await _lock_for_write(
        db, user, task_id, payload.expected_version, minimum="member"
    )
    row = await _approval_row(db, task.id)
    if row is None or row.state != "pending":
        raise conflict("approval_not_pending", "This task has no pending approval request.")
    if not (
        row.requested_by_id == user.id or task.creator_id == user.id or has_role(role, "admin")
    ):
        raise forbidden()
    approvers = await _approver_rows(db, row.id)
    now = utcnow()
    row.state = "cancelled"
    row.decided_by_id = user.id
    row.decided_at = now
    row.decision_note = payload.note
    row.version += 1
    task.version += 1
    activity = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.approval_cancelled",
        changes={
            "action": "cancelled",
            "approval_state": "cancelled",
            "policy": row.policy,
            "approver_ids": [entry.user_id for entry, _ in approvers],
            "note": payload.note,
        },
    )
    await _notify_cancelled(
        db,
        task=task,
        project=project,
        actor=user,
        approvers=[entry for _, entry in approvers],
        activity_id=activity.id,
        note=payload.note,
    )
    await db.commit()
    await publish_activity_row(db, activity)
    return await load_approval(db, task, user=user, role=role)


async def get_approval(db: AsyncSession, user: User, task_id: int) -> TaskApprovalRead:
    """Current approval of one visible task (viewer+)."""
    task, _project, role = await resolve_task(db, user, task_id)
    return await load_approval(db, task, user=user, role=role)


async def list_approvals(
    db: AsyncSession,
    user: User,
    *,
    workspace_id: int | None = None,
    project_id: int | None = None,
    state: ApprovalListState = "pending",
    approver_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Items[ApprovalListItemRead]:
    """Approval requests across visible projects, newest request first.

    ``approver_id=me`` is the My Approvals view; ``workspace_id`` and
    ``project_id` narrow it the same way the task list does. Invisible
    workspaces/projects are 404, visible-but-insufficient 403.
    """
    if project_id is not None:
        await require_project_role(db, user, project_id, "viewer")
    if workspace_id is not None:
        await require_workspace_role(db, user, workspace_id, "viewer")
    stmt = (
        select(TaskApproval, Task, Project, User)
        .join(Task, Task.id == TaskApproval.task_id)
        .join(Project, Project.id == Task.project_id)
        .outerjoin(User, User.id == TaskApproval.requested_by_id)
        .where(
            Project.id.in_(visible_project_id_select(user)),
            Task.deleted_at.is_(None),
        )
    )
    if workspace_id is not None:
        stmt = stmt.where(Project.workspace_id == workspace_id)
    if project_id is not None:
        stmt = stmt.where(Project.id == project_id)
    if state != "all":
        stmt = stmt.where(TaskApproval.state == state)
    if approver_id is not None:
        wanted = parse_user_filter(approver_id, "approver_id", user.id)
        stmt = stmt.where(
            exists(
                select(1).where(
                    TaskApprovalApprover.approval_id == TaskApproval.id,
                    TaskApprovalApprover.user_id == wanted,
                )
            )
        )
    stmt = stmt.order_by(TaskApproval.requested_at.desc(), TaskApproval.id.desc())
    stmt = stmt.offset(offset).limit(limit)
    rows = (await db.execute(stmt)).all()
    approval_ids = [row[0].id for row in rows]
    approver_map: dict[int, list[ApprovalApproverRead]] = {
        approval_id: [] for approval_id in approval_ids
    }
    my_decisions: dict[int, str] = {}
    if approval_ids:
        approver_rows = await db.execute(
            select(TaskApprovalApprover, User)
            .join(User, User.id == TaskApprovalApprover.user_id)
            .where(TaskApprovalApprover.approval_id.in_(approval_ids))
            .order_by(TaskApprovalApprover.approval_id, TaskApprovalApprover.user_id)
        )
        for entry, approver_user in approver_rows.all():
            approver_map[entry.approval_id].append(
                ApprovalApproverRead(
                    user=user_ref(approver_user),
                    decision=cast(ApprovalDecision, str(entry.decision)),
                    decided_at=entry.decided_at,
                    decision_note=entry.decision_note,
                )
            )
            if approver_user.id == user.id:
                my_decisions[entry.approval_id] = str(entry.decision)
    items = [
        ApprovalListItemRead(
            task_id=task.id,
            task_key=f"{project.key_prefix}-{task.task_number}",
            task_title=task.title,
            project_id=project.id,
            project_name=project.name,
            project_key=project.key_prefix,
            workspace_id=project.workspace_id,
            state=cast(ApprovalState, str(row.state)),
            policy=cast(ApprovalPolicy, str(row.policy)),
            round=int(row.round),
            requested_by=user_ref(requester) if requester is not None else None,
            requested_at=row.requested_at,
            decided_at=row.decided_at,
            due_date=task.due_date,
            priority=str(task.priority),
            approvers=approver_map.get(row.id, []),
            my_decision=(
                cast(ApprovalDecision, my_decisions[row.id]) if row.id in my_decisions else None
            ),
            version=task.version,
        )
        for row, task, project, requester in rows
    ]
    return Items(items=items)
