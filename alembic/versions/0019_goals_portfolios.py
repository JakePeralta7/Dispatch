"""Goals/OKRs and portfolios (E22): strategy layer over projects and tasks.

Adds five tables:

* ``goal`` -- workspace-scoped objective or key result with owner, status,
  progress mode (manual, linked projects/tasks), manual progress and an
  optimistic ``version``; a key result may point at one objective;
* ``goal_project`` / ``goal_task`` -- visibility-scoped rollup links;
* ``portfolio`` -- a named group of projects with an optimistic version;
* ``portfolio_project`` -- its project links.

Also widens the ``dashboard_widget.kind`` CHECK so saved dashboards can carry
``goal`` and ``portfolio`` widgets (the config stays JSONB, validated by the
service). No existing data is touched.

Revision ID: 0019_goals_portfolios
Revises: 0018
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_goals_portfolios"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_WIDGET_KINDS = "('count', 'completion', 'overdue', 'workload')"
_NEW_WIDGET_KINDS = "('count', 'completion', 'overdue', 'workload', 'goal', 'portfolio')"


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
        "goal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("parent_goal_id", sa.Integer(), nullable=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=16), server_default="objective", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="not_started", nullable=False),
        sa.Column("progress_mode", sa.String(length=16), server_default="manual", nullable=False),
        sa.Column("progress", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('objective', 'key_result')", name="kind"),
        sa.CheckConstraint(
            "status IN ('not_started', 'on_track', 'at_risk', 'off_track', 'completed', "
            "'cancelled')",
            name="status",
        ),
        sa.CheckConstraint(
            "progress_mode IN ('manual', 'projects', 'tasks')", name="progress_mode"
        ),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="progress_range"),
        sa.CheckConstraint(
            "parent_goal_id IS NULL OR parent_goal_id <> id", name="parent_not_self"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_goal_id"], ["goal.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_goal_workspace_id", "goal", ["workspace_id"])
    op.create_index("ix_goal_parent_goal_id", "goal", ["parent_goal_id"])
    op.create_index("ix_goal_owner_id", "goal", ["owner_id"])

    op.create_table(
        "goal_project",
        sa.Column("goal_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["goal_id"], ["goal.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("goal_id", "project_id"),
    )
    op.create_index("ix_goal_project_project_id", "goal_project", ["project_id"])

    op.create_table(
        "goal_task",
        sa.Column("goal_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["goal_id"], ["goal.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("goal_id", "task_id"),
    )
    op.create_index("ix_goal_task_task_id", "goal_task", ["task_id"])

    op.create_table(
        "portfolio",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_portfolio_workspace_id", "portfolio", ["workspace_id"])
    op.create_index("ix_portfolio_owner_id", "portfolio", ["owner_id"])

    op.create_table(
        "portfolio_project",
        sa.Column("portfolio_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolio.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("portfolio_id", "project_id"),
    )
    op.create_index("ix_portfolio_project_project_id", "portfolio_project", ["project_id"])

    # migration-lint: waive MIG003 -- immediately replaced by a strictly wider check; old code's values stay valid
    op.drop_constraint("kind", "dashboard_widget", type_="check")
    op.create_check_constraint("kind", "dashboard_widget", f"kind IN {_NEW_WIDGET_KINDS}")


def downgrade() -> None:
    # Remove strategy widgets before narrowing the CHECK (they would violate it).
    op.execute("DELETE FROM dashboard_widget WHERE kind IN ('goal', 'portfolio')")
    op.drop_constraint("kind", "dashboard_widget", type_="check")
    op.create_check_constraint("kind", "dashboard_widget", f"kind IN {_OLD_WIDGET_KINDS}")

    op.drop_index("ix_portfolio_project_project_id", table_name="portfolio_project")
    op.drop_table("portfolio_project")
    op.drop_index("ix_portfolio_owner_id", table_name="portfolio")
    op.drop_index("ix_portfolio_workspace_id", table_name="portfolio")
    op.drop_table("portfolio")
    op.drop_index("ix_goal_task_task_id", table_name="goal_task")
    op.drop_table("goal_task")
    op.drop_index("ix_goal_project_project_id", table_name="goal_project")
    op.drop_table("goal_project")
    op.drop_index("ix_goal_owner_id", table_name="goal")
    op.drop_index("ix_goal_parent_goal_id", table_name="goal")
    op.drop_index("ix_goal_workspace_id", table_name="goal")
    op.drop_table("goal")
