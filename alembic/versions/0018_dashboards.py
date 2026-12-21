"""Dashboards: saved reports, extensible widgets and per-user defaults.

Adds three tables:

* ``dashboard`` -- a workspace-scoped saved report: owner, sharing
  (private/project/workspace), validated filters (JSONB) and an optimistic
  ``version``;
* ``dashboard_widget`` -- ordered widgets per dashboard; ``kind`` is
  CHECK-constrained and ``config`` is one JSONB object validated by the
  service, so a new widget kind never needs a migration;
* ``dashboard_default`` -- each user's default dashboard per workspace,
  separate from the dashboard row so a shared dashboard can be a default
  without editing its owner's record.

No existing data is touched. The completion-report index
(``ix_task_project_completed_at``) is the only change to an existing
table: a partial index on completed tasks by project, which keeps the
completion-over-time aggregate an index scan.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-21 00:00:00.000000

Renumbered to 0018 when rebasing onto main after EAB-86 (notifications,
0016) and EAB-95 (timeline, 0017) landed. The chain stays linear:
0015 -> 0016 -> 0017 -> 0018.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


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
        "dashboard",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sharing", sa.String(length=20), server_default="private", nullable=False),
        sa.Column("filters", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("sharing IN ('private', 'project', 'workspace')", name="sharing"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dashboard_workspace_id", "dashboard", ["workspace_id"])
    op.create_index("ix_dashboard_project_id", "dashboard", ["project_id"])
    op.create_index("ix_dashboard_user_id", "dashboard", ["user_id"])
    op.create_table(
        "dashboard_widget",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dashboard_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("config", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("position_key", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('count', 'completion', 'overdue', 'workload')", name="kind"),
        sa.ForeignKeyConstraint(["dashboard_id"], ["dashboard.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_dashboard_widget_dashboard_position",
        "dashboard_widget",
        ["dashboard_id", "position_key"],
    )
    op.create_table(
        "dashboard_default",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("dashboard_id", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dashboard_id"], ["dashboard.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "workspace_id"),
    )
    op.create_index("ix_dashboard_default_dashboard_id", "dashboard_default", ["dashboard_id"])
    # Partial index: only completed rows are ever aggregated by completion
    # reports, and they are a small fraction of a project's tasks.
    # migration-lint: waive MIG009 -- Dispatch applies migrations at startup in
    # the single app process before serving, so the brief non-concurrent build
    # cannot block live writers; a concurrent build deadlocks on the startup
    # advisory lock (the same rationale as 0007/0013).
    op.create_index(
        "ix_task_project_completed_at",
        "task",
        ["project_id", "completed_at"],
        postgresql_where=sa.text("completed_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_task_project_completed_at", table_name="task")
    op.drop_index("ix_dashboard_default_dashboard_id", table_name="dashboard_default")
    op.drop_table("dashboard_default")
    op.drop_index("ix_dashboard_widget_dashboard_position", table_name="dashboard_widget")
    op.drop_table("dashboard_widget")
    op.drop_index("ix_dashboard_user_id", table_name="dashboard")
    op.drop_index("ix_dashboard_project_id", table_name="dashboard")
    op.drop_index("ix_dashboard_workspace_id", table_name="dashboard")
    op.drop_table("dashboard")
