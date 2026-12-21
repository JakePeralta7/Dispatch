"""Time tracking: manual/timer time entries, weekly timesheets and time widget.

Adds two tables and widens the dashboard widget-kind constraint:

* ``time_entry`` -- user time on one task: manual duration or a timer
  (started_at/ended_at), local work_date, optimistic ``version``, one running
  timer per user via a partial unique index;
* ``timesheet`` -- weekly approval record per (user, workspace, Monday week
  start) with status draft/submitted/approved/rejected and ``version``;
* ``dashboard_widget.kind`` gains ``time`` by replacing the check constraint
  with a strictly wider one (old values stay valid; downgrade deletes time
  widgets first because the legacy constraint cannot represent them).

No existing rows are altered except the additive check widening.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 0024 widened the constraint to goal/portfolio; this revision adds time.
_LEGACY_WIDGET_KINDS = "('count', 'completion', 'overdue', 'workload', 'goal', 'portfolio')"
_WIDGET_KINDS = "('count', 'completion', 'overdue', 'workload', 'goal', 'portfolio', 'time')"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "time_entry",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("billable", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "duration_seconds IS NULL OR (duration_seconds >= 1 AND duration_seconds <= 86400)",
            name="duration_range",
        ),
        sa.CheckConstraint(
            "(started_at IS NULL AND ended_at IS NULL AND duration_seconds IS NOT NULL) OR "
            "(started_at IS NOT NULL AND ("
            "(ended_at IS NULL AND duration_seconds IS NULL) OR "
            "(ended_at IS NOT NULL AND duration_seconds IS NOT NULL AND ended_at > started_at)"
            "))",
            name="state",
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_time_entry_task_id", "time_entry", ["task_id"])
    op.create_index("ix_time_entry_project_work_date", "time_entry", ["project_id", "work_date"])
    op.create_index("ix_time_entry_user_work_date", "time_entry", ["user_id", "work_date"])
    op.create_index(
        "ix_time_entry_workspace_user_work_date",
        "time_entry",
        ["workspace_id", "user_id", "work_date"],
    )
    op.create_index(
        "uq_time_entry_running_user",
        "time_entry",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("started_at IS NOT NULL AND ended_at IS NULL"),
    )
    op.create_table(
        "timesheet",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'approved', 'rejected')", name="status"
        ),
        sa.CheckConstraint("EXTRACT(ISODOW FROM week_start) = 1", name="week_start_monday"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "workspace_id", "week_start", name="uq_timesheet_user_week"),
    )
    op.create_index("ix_timesheet_workspace_week", "timesheet", ["workspace_id", "week_start"])
    op.create_index("ix_timesheet_workspace_status", "timesheet", ["workspace_id", "status"])
    # migration-lint: waive MIG003 -- immediately replaced by a wider check; old values stay valid
    op.drop_constraint("kind", "dashboard_widget", type_="check")
    op.create_check_constraint("kind", "dashboard_widget", f"kind IN {_WIDGET_KINDS}")


def downgrade() -> None:
    op.execute("DELETE FROM dashboard_widget WHERE kind = 'time'")
    op.drop_constraint("kind", "dashboard_widget", type_="check")
    op.create_check_constraint("kind", "dashboard_widget", f"kind IN {_LEGACY_WIDGET_KINDS}")
    op.drop_index("ix_timesheet_workspace_status", table_name="timesheet")
    op.drop_index("ix_timesheet_workspace_week", table_name="timesheet")
    op.drop_table("timesheet")
    op.drop_index("uq_time_entry_running_user", table_name="time_entry")
    op.drop_index("ix_time_entry_workspace_user_work_date", table_name="time_entry")
    op.drop_index("ix_time_entry_user_work_date", table_name="time_entry")
    op.drop_index("ix_time_entry_project_work_date", table_name="time_entry")
    op.drop_index("ix_time_entry_task_id", table_name="time_entry")
    op.drop_table("time_entry")
