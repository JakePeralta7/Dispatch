"""Task approvals: current request, approver decisions (EAB-103).

Additive migration on the 0019 head (renumbered from the provisional 0018
after dashboards and automation rules merged first):

* ``task_approval`` -- one current approval per task (unique task_id) with
  state, any/all policy, round, requester/decider audit ids, decision note and
  its own version. A missing row is the API's ``not_required`` state.
* ``task_approval_approver`` -- the approver set and each approver's vote
  (unique per approval/user, user-first index for My Approvals).
* widens the ``notification.type`` check with the two approval kinds; old
  code only writes the previous subset, so the wider check is backward
  compatible during a rolling deploy.

Downgrade deletes the approval notifications the narrower check would reject,
restores the 0016 check and drops the two tables.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOTIFICATION_TYPES = (
    "('mention', 'assignment', 'comment', 'due_soon', 'overdue', 'task_update', "
    "'approval_requested', 'approval_decided')"
)
_LEGACY_NOTIFICATION_TYPES = (
    "('mention', 'assignment', 'comment', 'due_soon', 'overdue', 'task_update')"
)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "task_approval",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("policy", sa.String(length=8), server_default="any", nullable=False),
        sa.Column("round", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("requested_by_id", sa.Integer(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by_id", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "state IN ('pending', 'approved', 'changes_requested', 'rejected', 'cancelled')",
            name="state",
        ),
        sa.CheckConstraint("policy IN ('any', 'all')", name="policy"),
        sa.CheckConstraint("round >= 1", name="round_positive"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", name="uq_task_approval_task_id"),
    )
    op.create_index(
        "ix_task_approval_state_requested", "task_approval", ["state", "requested_at"]
    )

    op.create_table(
        "task_approval_approver",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("approval_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "decision", sa.String(length=24), server_default="pending", nullable=False
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "decision IN ('pending', 'approved', 'changes_requested', 'rejected')",
            name="decision",
        ),
        sa.ForeignKeyConstraint(["approval_id"], ["task_approval.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "approval_id", "user_id", name="uq_task_approval_approver_pair"
        ),
    )
    op.create_index(
        "ix_task_approval_approver_user", "task_approval_approver", ["user_id", "approval_id"]
    )

    # migration-lint: waive MIG003 -- immediately replaced by a strictly wider check; old code's values stay valid
    op.drop_constraint("type", "notification", type_="check")
    op.create_check_constraint(
        "type", "notification", f"type IN {_NOTIFICATION_TYPES}"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notification WHERE type IN ('approval_requested', 'approval_decided')"
    )
    op.drop_constraint("type", "notification", type_="check")
    op.create_check_constraint(
        "type", "notification", f"type IN {_LEGACY_NOTIFICATION_TYPES}"
    )
    op.drop_index("ix_task_approval_approver_user", table_name="task_approval_approver")
    op.drop_table("task_approval_approver")
    op.drop_index("ix_task_approval_state_requested", table_name="task_approval")
    op.drop_table("task_approval")
