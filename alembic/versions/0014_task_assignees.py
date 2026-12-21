"""Multiple assignees: the task_assignee join table.

One row per (task, user) with an ``is_primary`` marker mirroring the legacy
``task.assignee_id`` column. ``assignee_id`` is kept (and kept in sync by the
application) for backward compatibility: existing clients keep reading and
writing the primary assignee, while ``assignees[]`` exposes the full set.

Backfill: every non-null ``task.assignee_id`` becomes one primary row. The
legacy column is deliberately not rewritten, so downgrade (dropping the table)
loses only co-assignee rows, never the primary assignment.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
        "task_assignee",
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("task_id", "user_id"),
    )
    op.create_index(
        "ix_task_assignee_user_task", "task_assignee", ["user_id", "task_id"], unique=False
    )
    # At most one primary assignee per task. The service layer keeps exactly
    # one whenever the set is non-empty.
    op.create_index(
        "uq_task_assignee_primary",
        "task_assignee",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )
    op.execute(
        sa.text(
            "INSERT INTO task_assignee (task_id, user_id, is_primary) "
            "SELECT id, assignee_id, true FROM task WHERE assignee_id IS NOT NULL"
        )
    )


def downgrade() -> None:
    op.drop_table("task_assignee")
