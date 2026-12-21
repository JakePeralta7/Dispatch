"""Approval read helpers shared by task reads and the approvals service.

Deliberately free of task-service imports so ``app.services.tasks.reads``
can call it without an import cycle. Authorization (visibility and role) is
the caller's job: the helpers only shape rows into the API read models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActivityEvent, Task, TaskApproval, TaskApprovalApprover, User
from app.schemas.approvals import (
    ApprovalApproverRead,
    ApprovalHistoryRead,
    TaskApprovalRead,
)
from app.schemas.users import user_ref
from app.services.authz import has_role
from app.vocabularies import ApprovalDecision, ApprovalPolicy, ApprovalState

#: Activity verbs that make up the approval history (newest first).
APPROVAL_ACTIVITY_VERBS: tuple[str, ...] = (
    "task.approval_requested",
    "task.approval_approved",
    "task.approval_changes_requested",
    "task.approval_rejected",
    "task.approval_cancelled",
)

#: History entries returned with one detail read.
HISTORY_LIMIT = 50


@dataclass(slots=True)
class ApprovalSummary:
    """Compact approval fields embedded in every task list/board row."""

    state: ApprovalState = "not_required"
    pending: bool = False
    approver_ids: list[int] = field(default_factory=list)
    my_decision: ApprovalDecision | None = None


async def approval_summaries(
    db: AsyncSession, user_id: int, task_ids: list[int]
) -> dict[int, ApprovalSummary]:
    """Batched approval summary per task id (default not_required)."""
    summaries = {task_id: ApprovalSummary() for task_id in task_ids}
    if not task_ids:
        return summaries
    rows = await db.execute(
        select(
            TaskApproval.task_id,
            TaskApproval.state,
            TaskApprovalApprover.user_id,
            TaskApprovalApprover.decision,
        )
        .outerjoin(
            TaskApprovalApprover,
            TaskApprovalApprover.approval_id == TaskApproval.id,
        )
        .where(TaskApproval.task_id.in_(task_ids))
    )
    for task_id, state, approver_id, decision in rows.all():
        summary = summaries[int(task_id)]
        summary.state = cast(ApprovalState, str(state))
        summary.pending = state == "pending"
        if approver_id is not None:
            summary.approver_ids.append(int(approver_id))
            if int(approver_id) == user_id:
                summary.my_decision = cast(ApprovalDecision, str(decision))
    for summary in summaries.values():
        summary.approver_ids.sort()
    return summaries


async def approval_history(
    db: AsyncSession, task_id: int, *, limit: int = HISTORY_LIMIT
) -> list[ApprovalHistoryRead]:
    """Approval activity entries for one task, newest first."""
    rows = await db.execute(
        select(ActivityEvent, User)
        .outerjoin(User, User.id == ActivityEvent.actor_id)
        .where(
            ActivityEvent.task_id == task_id,
            ActivityEvent.verb.in_(APPROVAL_ACTIVITY_VERBS),
        )
        .order_by(ActivityEvent.id.desc())
        .limit(limit)
    )
    history: list[ApprovalHistoryRead] = []
    for event, actor in rows.all():
        changes = event.changes or {}
        raw_state = changes.get("approval_state")
        raw_policy = changes.get("policy")
        raw_approvers = changes.get("approver_ids")
        history.append(
            ApprovalHistoryRead(
                id=event.id,
                action=str(changes.get("action") or event.verb.rsplit(".", 1)[-1]),
                state=cast(ApprovalState, raw_state) if isinstance(raw_state, str) else None,
                actor=user_ref(actor) if actor is not None else None,
                note=str(changes["note"]) if changes.get("note") is not None else None,
                policy=(cast(ApprovalPolicy, raw_policy) if isinstance(raw_policy, str) else None),
                approver_ids=(
                    [int(value) for value in raw_approvers]
                    if isinstance(raw_approvers, list)
                    else []
                ),
                created_at=event.created_at,
            )
        )
    return history


async def load_approval(db: AsyncSession, task: Task, *, user: User, role: str) -> TaskApprovalRead:
    """Full approval read for one task (state, approvers, history, affordances)."""
    row = await db.scalar(select(TaskApproval).where(TaskApproval.task_id == task.id))
    history = await approval_history(db, task.id)
    if row is None:
        return TaskApprovalRead(
            task_id=task.id, state="not_required", version=task.version, history=history
        )
    approver_rows = (
        await db.execute(
            select(TaskApprovalApprover, User)
            .join(User, User.id == TaskApprovalApprover.user_id)
            .where(TaskApprovalApprover.approval_id == row.id)
            .order_by(TaskApprovalApprover.user_id)
        )
    ).all()
    requester = await db.get(User, row.requested_by_id) if row.requested_by_id else None
    decider = await db.get(User, row.decided_by_id) if row.decided_by_id else None
    my_row = next((entry for entry, _ in approver_rows if entry.user_id == user.id), None)
    is_admin = has_role(role, "admin")
    can_decide = row.state == "pending" and (
        (my_row is not None and my_row.decision == "pending" and has_role(role, "member"))
        # An admin who is not an approver may override; once they have cast a
        # vote their pending row (or terminal state) is the normal path.
        or (my_row is None and is_admin)
    )
    can_cancel = row.state == "pending" and (
        row.requested_by_id == user.id or task.creator_id == user.id or is_admin
    )
    return TaskApprovalRead(
        task_id=task.id,
        state=cast(ApprovalState, str(row.state)),
        policy=cast(ApprovalPolicy, str(row.policy)),
        round=int(row.round),
        requested_by=user_ref(requester) if requester is not None else None,
        requested_at=row.requested_at,
        decided_by=user_ref(decider) if decider is not None else None,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        approvers=[
            ApprovalApproverRead(
                user=user_ref(approver_user),
                decision=cast(ApprovalDecision, str(entry.decision)),
                decided_at=entry.decided_at,
                decision_note=entry.decision_note,
            )
            for entry, approver_user in approver_rows
        ],
        my_decision=(cast(ApprovalDecision, str(my_row.decision)) if my_row is not None else None),
        can_decide=can_decide,
        can_cancel=can_cancel,
        version=task.version,
        history=history,
    )
