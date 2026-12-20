"""Scheduler jobs, task recurrence and reminder ledgers (expand).

Additive migration on the 0006 head:

* ``task_recurrence`` -- one structured rule per series, carried by the
  current occurrence task (unique ``task_id``).
* ``task_recurrence_occurrence`` -- append-only ledger; the unique
  ``(recurrence_id, source_task_id)`` pair is the exactly-once proof.
* ``scheduler_job`` -- durable work queue with attempts, dead-letter state
  and a nullable unique idempotency key.
* ``task_reminder`` -- sent-reminder ledger (unique task/kind/due date)
  linking each delivery to its activity row.
* ``task.reminder_lead_minutes`` -- nullable per-task due-soon override
  (NULL = instance default, 0 = disabled) with a bounded CHECK.

Downgrade drops the new tables and the task column (the CHECK goes with
the column). Nothing pre-existing is altered beyond that additive column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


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


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "task_recurrence",
        _id(),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("freq", sa.String(length=16), nullable=False),
        sa.Column("interval", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("weekdays", JSONB, nullable=True),
        sa.Column("month_days", JSONB, nullable=True),
        sa.Column("until_date", sa.Date(), nullable=True),
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_generated_task_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "freq IN ('daily', 'weekly', 'monthly', 'yearly')",
            name="freq",
        ),
        sa.CheckConstraint("interval >= 1", name="interval_positive"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", name="uq_task_recurrence_task_id"),
    )
    op.create_index(
        "ix_task_recurrence_project_id", "task_recurrence", ["project_id"], unique=False
    )

    op.create_table(
        "task_recurrence_occurrence",
        _id(),
        sa.Column("recurrence_id", sa.Integer(), nullable=False),
        sa.Column("source_task_id", sa.Integer(), nullable=False),
        sa.Column("generated_task_id", sa.Integer(), nullable=True),
        sa.Column("occurrence_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["recurrence_id"], ["task_recurrence.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "recurrence_id",
            "source_task_id",
            name="uq_task_recurrence_occurrence_source",
        ),
    )
    op.create_index(
        "ix_task_recurrence_occurrence_generated",
        "task_recurrence_occurrence",
        ["generated_task_id"],
        unique=False,
    )

    op.create_table(
        "scheduler_job",
        _id(),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="pending", nullable=False
        ),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=100), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'dead_letter')",
            name="status",
        ),
        sa.CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        sa.CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_scheduler_job_idempotency_key"),
    )
    op.create_index(
        "ix_scheduler_job_status_run_at", "scheduler_job", ["status", "run_at"], unique=False
    )
    op.create_index("ix_scheduler_job_kind", "scheduler_job", ["kind"], unique=False)

    op.create_table(
        "task_reminder",
        _id(),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('due_soon', 'overdue')", name="kind"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["activity_id"], ["activity_event.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "task_id", "kind", "due_date", name="uq_task_reminder_triple"
        ),
    )
    op.create_index(
        "ix_task_reminder_activity_id", "task_reminder", ["activity_id"], unique=False
    )

    op.add_column("task", sa.Column("reminder_lead_minutes", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "reminder_lead_range",
        "task",
        "reminder_lead_minutes IS NULL OR "
        "(reminder_lead_minutes >= 0 AND reminder_lead_minutes <= 10080)",
    )


def downgrade() -> None:
    op.drop_constraint("reminder_lead_range", "task", type_="check")
    op.drop_column("task", "reminder_lead_minutes")
    op.drop_index("ix_task_reminder_activity_id", table_name="task_reminder")
    op.drop_table("task_reminder")
    op.drop_index("ix_scheduler_job_kind", table_name="scheduler_job")
    op.drop_index("ix_scheduler_job_status_run_at", table_name="scheduler_job")
    op.drop_table("scheduler_job")
    op.drop_index(
        "ix_task_recurrence_occurrence_generated",
        table_name="task_recurrence_occurrence",
    )
    op.drop_table("task_recurrence_occurrence")
    op.drop_index("ix_task_recurrence_project_id", table_name="task_recurrence")
    op.drop_table("task_recurrence")