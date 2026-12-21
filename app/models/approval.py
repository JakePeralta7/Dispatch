"""Task approval requests: current state per task plus approver decisions.

One ``task_approval`` row exists per task that has ever been put through
approval (a missing row is the API's ``not_required`` state). Re-requesting
reuses the row and increments its round; the immutable history lives in
``activity_event`` (the same rows the task activity feed reads), so there is
no second audit table. ``task.version`` is the optimistic-concurrency token
for every approval transition, not this row's own counter: an approval write
shares the version stream with field edits and stale clients conflict.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import (
    APPROVAL_DECISIONS,
    APPROVAL_POLICIES,
    APPROVAL_ROW_STATES,
)


class TaskApproval(TimestampMixin, Base):
    """The current approval request of one task (at most one per task).

    ``state`` is pending/approved/changes_requested/rejected/cancelled;
    ``round`` counts requests; ``requested_by_id``/``decided_by_id`` keep the
    audit principals (SET NULL if a user is deleted). Approval never writes
    ``task.status_id`` or ``task.completed_at``: the status transition service
    stays their single owner.
    """

    __tablename__ = "task_approval"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    policy: Mapped[str] = mapped_column(
        String(8), nullable=False, default="any", server_default="any"
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        UniqueConstraint("task_id", name="uq_task_approval_task_id"),
        CheckConstraint(enum_check("state", APPROVAL_ROW_STATES), name="state"),
        CheckConstraint(enum_check("policy", APPROVAL_POLICIES), name="policy"),
        CheckConstraint("round >= 1", name="round_positive"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_task_approval_state_requested", "state", "requested_at"),
    )


class TaskApprovalApprover(TimestampMixin, Base):
    """One approver of a request and their decision.

    The unique (approval_id, user_id) pair makes the approver set a set; the
    user-first index serves the "My Approvals" fan-out. Decisions are reset
    when a request is re-opened.
    """

    __tablename__ = "task_approval_approver"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    approval_id: Mapped[int] = mapped_column(
        ForeignKey("task_approval.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("approval_id", "user_id", name="uq_task_approval_approver_pair"),
        CheckConstraint(enum_check("decision", APPROVAL_DECISIONS), name="decision"),
        Index("ix_task_approval_approver_user", "user_id", "approval_id"),
    )
