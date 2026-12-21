"""Automation rules and their run log (EAB-91).

Additive migration on the 0016 head:

* ``automation_rule`` -- project- or workspace-scoped trigger/conditions/
  actions JSONB with an optimistic ``version``, enabled flag, run-as user and
  ordering. ``project_id`` NULL means the rule applies workspace-wide.
* ``automation_run`` -- execution queue and audit log: unique dedupe key,
  depth guard, terminal status, per-action results, duration and error. The
  scheduler drives the ``automation.run`` jobs that claim these rows.

Downgrade drops the run log before the rules it references; nothing
pre-existing is altered.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())

TRIGGERS = (
    "'task.created', 'task.updated', 'task.status_changed', 'task.due_soon', "
    "'task.overdue', 'comment.added', 'form.submitted', 'scheduled'"
)
RUN_STATUSES = "'pending', 'running', 'succeeded', 'failed', 'skipped', 'dead_letter'"
RUN_SOURCES = "'activity', 'scheduler', 'manual'"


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
        "automation_rule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("trigger", sa.String(length=50), nullable=False),
        sa.Column("trigger_config", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column(
            "conditions",
            JSONB,
            server_default=sa.text('\'{"match": "all", "items": []}\'::jsonb'),
            nullable=False,
        ),
        sa.Column("actions", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("run_as_user_id", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(f"trigger IN ({TRIGGERS})", name="trigger"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint("position >= 0", name="position_nonnegative"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_as_user_id"], ["user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_automation_rule_workspace_id", "automation_rule", ["workspace_id"])
    op.create_index(
        "ix_automation_rule_project_id_position",
        "automation_rule",
        ["project_id", "position"],
    )
    op.create_index(
        "uq_automation_rule_project_name",
        "automation_rule",
        ["project_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("project_id IS NOT NULL"),
    )
    op.create_index(
        "uq_automation_rule_workspace_name",
        "automation_rule",
        ["workspace_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("project_id IS NULL"),
    )

    op.create_table(
        "automation_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=50), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("depth", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("actions", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(f"status IN ({RUN_STATUSES})", name="status"),
        sa.CheckConstraint(f"source IN ({RUN_SOURCES})", name="source"),
        sa.CheckConstraint(f"trigger IN ({TRIGGERS})", name="trigger"),
        sa.CheckConstraint("depth >= 0 AND depth <= 3", name="depth_range"),
        sa.CheckConstraint("attempt >= 0", name="attempt_nonnegative"),
        sa.CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_nonnegative"),
        sa.ForeignKeyConstraint(["rule_id"], ["automation_rule.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["activity_id"], ["activity_event.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key", name="uq_automation_run_dedupe_key"),
    )
    op.create_index("ix_automation_run_rule_id_id", "automation_run", ["rule_id", "id"])
    op.create_index("ix_automation_run_status_id", "automation_run", ["status", "id"])
    op.create_index("ix_automation_run_created_at", "automation_run", ["created_at"])
    op.create_index("ix_automation_run_activity_id", "automation_run", ["activity_id"])
    op.create_index("ix_automation_run_task_id", "automation_run", ["task_id"])
    op.create_index("ix_automation_run_actor_id", "automation_run", ["actor_id"])


def downgrade() -> None:
    op.drop_index("ix_automation_run_created_at", table_name="automation_run")
    op.drop_index("ix_automation_run_actor_id", table_name="automation_run")
    op.drop_index("ix_automation_run_task_id", table_name="automation_run")
    op.drop_index("ix_automation_run_activity_id", table_name="automation_run")
    op.drop_index("ix_automation_run_status_id", table_name="automation_run")
    op.drop_index("ix_automation_run_rule_id_id", table_name="automation_run")
    op.drop_table("automation_run")
    op.drop_index("uq_automation_rule_workspace_name", table_name="automation_rule")
    op.drop_index("uq_automation_rule_project_name", table_name="automation_rule")
    op.drop_index("ix_automation_rule_project_id_position", table_name="automation_rule")
    op.drop_index("ix_automation_rule_workspace_id", table_name="automation_rule")
    op.drop_table("automation_rule")
