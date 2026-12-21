"""Approval HTTP routes: request/decision/cancel plus the approvals list.

Thin adapters over app.services.approvals; authorization, version checks,
activity and notifications all live in the service. The task detail read
embeds the same TaskApprovalRead, so the panel can render from either.
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import Caller, DbSession
from app.schemas.approvals import (
    ApprovalCancel,
    ApprovalDecisionCreate,
    ApprovalListItemRead,
    ApprovalListState,
    ApprovalRequestCreate,
    TaskApprovalRead,
)
from app.schemas.common import Items
from app.services import approvals as approval_service

router = APIRouter(tags=["approvals"])


@router.get("/approvals", response_model=Items[ApprovalListItemRead])
async def list_approvals(
    db: DbSession,
    current: Caller,
    workspace_id: int | None = Query(default=None, ge=1),
    project_id: int | None = Query(default=None, ge=1),
    state: ApprovalListState = Query(default="pending"),
    approver_id: str | None = Query(
        default=None,
        description="User id or 'me'; 'me' is the My Approvals view.",
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Items[ApprovalListItemRead]:
    """Approvals across visible projects, newest request first.

    Defaults to pending requests; ``approver_id=me`` narrows to requests where
    the caller is an approver. Invisible workspaces/projects are 404.
    """
    return await approval_service.list_approvals(
        db,
        current.user,
        workspace_id=workspace_id,
        project_id=project_id,
        state=state,
        approver_id=approver_id,
        limit=limit,
        offset=offset,
    )


@router.get("/tasks/{task_id}/approval", response_model=TaskApprovalRead)
async def get_task_approval(task_id: int, db: DbSession, current: Caller) -> TaskApprovalRead:
    """Current approval, approver decisions and history for one task (viewer+)."""
    return await approval_service.get_approval(db, current.user, task_id)


@router.post(
    "/tasks/{task_id}/approval/request",
    response_model=TaskApprovalRead,
)
async def request_task_approval(
    task_id: int,
    payload: ApprovalRequestCreate,
    db: DbSession,
    current: Caller,
) -> TaskApprovalRead:
    """Request approval from one or more project members (member+).

    Re-requesting is allowed after a terminal state (it starts a new round);
    a still-pending request is 409 ``approval_pending``. The payload's
    ``expected_version`` must match the task version.
    """
    return await approval_service.request_approval(db, current.user, task_id, payload)


@router.post("/tasks/{task_id}/approval/decide", response_model=TaskApprovalRead)
async def decide_task_approval(
    task_id: int,
    payload: ApprovalDecisionCreate,
    db: DbSession,
    current: Caller,
) -> TaskApprovalRead:
    """Approve, request changes or reject (listed approver or project admin+).

    The multi-approver policy is any (one approval decides) or all (every
    approver must approve); any rejection rejects and any change request asks
    for changes. Approval never moves the task status.
    """
    return await approval_service.decide_approval(db, current.user, task_id, payload)


@router.post("/tasks/{task_id}/approval/cancel", response_model=TaskApprovalRead)
async def cancel_task_approval(
    task_id: int,
    payload: ApprovalCancel,
    db: DbSession,
    current: Caller,
) -> TaskApprovalRead:
    """Cancel a pending request (requester, task creator or project admin+)."""
    return await approval_service.cancel_approval(db, current.user, task_id, payload)
