"""Workload & capacity planning (E20): workspace settings and user capacities.

Adds two tables:

* ``workload_setting`` -- one row per workspace: estimate unit
  (``points``/``hours``), default weekly capacity and an optimistic
  ``version``. An absent row means the defaults (points, 40, version 1).
* ``workload_capacity`` -- an optional per-user weekly capacity override,
  keyed by (workspace, user), with its own ``version``. Deleting the row
  restores the workspace default.

Also adds a partial index for workload task scans: open, non-deleted tasks by
workspace and due date. No existing data is touched.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-21 00:00:00.000000

Renumbered to 0026 when rebasing onto main: the original 0019 collided with
0019_automation_rules. The chain is ... -> 0018 (dashboards) -> 0019
(automation) -> 0020 (approvals) -> 0021 (overview) -> 0022 (security) ->
0023 (forms) -> 0024 (goals) -> 0025 (time tracking) -> 0026 (workload).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
        "workload_setting",
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("estimate_unit", sa.String(length=16), server_default="points", nullable=False),
        sa.Column(
            "default_weekly_capacity",
            sa.Integer(),
            server_default=sa.text("40"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("estimate_unit IN ('points', 'hours')", name="estimate_unit"),
        sa.CheckConstraint(
            "default_weekly_capacity >= 1 AND default_weekly_capacity <= 10000",
            name="default_weekly_capacity_range",
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workspace_id"),
    )
    op.create_table(
        "workload_capacity",
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("weekly_capacity", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "weekly_capacity >= 1 AND weekly_capacity <= 10000",
            name="weekly_capacity_range",
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workspace_id", "user_id"),
    )
    op.create_index("ix_workload_capacity_user_id", "workload_capacity", ["user_id"])
    # Partial index for the open-task workload scan (workspace + due range).
    # migration-lint: waive MIG009 -- Dispatch applies migrations at startup in
    # the single app process before serving, so the brief non-concurrent build
    # cannot block live writers; a concurrent build deadlocks on the startup
    # advisory lock (the same rationale as 0007/0013/0018).
    op.create_index(
        "ix_task_workspace_due_open",
        "task",
        ["workspace_id", "due_date"],
        postgresql_where=sa.text("completed_at IS NULL AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_task_workspace_due_open", table_name="task")
    op.drop_index("ix_workload_capacity_user_id", table_name="workload_capacity")
    op.drop_table("workload_capacity")
    op.drop_table("workload_setting")
