"""Approval request/decision payloads and read models.

The write payloads always require ``expected_version`` (the task's version):
omitting it is a 422, never a silently unprotected write. Read models carry
the approver decisions plus the task version a client must echo back.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.users import UserRef
from app.vocabularies import ApprovalDecision, ApprovalPolicy, ApprovalState

NoteText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
ApproverIds = Annotated[list[int], Field(min_length=1, max_length=50)]
Decision = Literal["approved", "changes_requested", "rejected"]
#: List filter: "all" means every stored state (not_required has no row).
ApprovalListState = Literal[
    "pending", "approved", "changes_requested", "rejected", "cancelled", "all"
]


class ApprovalRequestCreate(BaseModel):
    """Open (or re-open) approval on a task."""

    approver_ids: ApproverIds
    policy: ApprovalPolicy = Field(
        default="any",
        description="any: one approval decides; all: every approver must approve.",
    )
    note: NoteText | None = Field(
        default=None, description="Message for the approvers (also the request note)."
    )
    expected_version: int = Field(
        ge=1, description="The task's current version; stale values are 409 version_conflict."
    )


class ApprovalDecisionCreate(BaseModel):
    """Record one approver decision (or an admin override)."""

    decision: Decision
    note: NoteText | None = None
    expected_version: int = Field(ge=1)


class ApprovalCancel(BaseModel):
    """Cancel a pending approval request."""

    note: NoteText | None = None
    expected_version: int = Field(ge=1)


class ApprovalApproverRead(BaseModel):
    user: UserRef
    decision: ApprovalDecision
    decided_at: datetime | None
    decision_note: str | None


class ApprovalHistoryRead(BaseModel):
    """One immutable approval activity entry, newest first."""

    id: int
    action: str
    state: ApprovalState | None
    actor: UserRef | None
    note: str | None
    policy: ApprovalPolicy | None
    approver_ids: list[int] = Field(default_factory=list)
    created_at: datetime


class TaskApprovalRead(BaseModel):
    """Current approval of one task plus its history and caller affordances."""

    task_id: int
    state: ApprovalState
    policy: ApprovalPolicy | None = None
    round: int = 0
    requested_by: UserRef | None = None
    requested_at: datetime | None = None
    decided_by: UserRef | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    approvers: list[ApprovalApproverRead] = Field(default_factory=list)
    my_decision: ApprovalDecision | None = None
    can_decide: bool = False
    can_cancel: bool = False
    version: int
    history: list[ApprovalHistoryRead] = Field(default_factory=list)


class ApprovalListItemRead(BaseModel):
    """One row of the workspace / My Approvals pending list."""

    task_id: int
    task_key: str
    task_title: str
    project_id: int
    project_name: str
    project_key: str
    workspace_id: int
    state: ApprovalState
    policy: ApprovalPolicy
    round: int
    requested_by: UserRef | None
    requested_at: datetime
    decided_at: datetime | None
    due_date: date | None
    priority: str
    approvers: list[ApprovalApproverRead] = Field(default_factory=list)
    my_decision: ApprovalDecision | None = None
    version: int


__all__ = [
    "ApprovalApproverRead",
    "ApprovalCancel",
    "ApprovalDecisionCreate",
    "ApprovalHistoryRead",
    "ApprovalListItemRead",
    "ApprovalListState",
    "ApprovalRequestCreate",
    "TaskApprovalRead",
]
