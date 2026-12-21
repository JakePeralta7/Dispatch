"""Dependencies enforcement policy and task milestones.

Two additive columns (EAB-94):

* ``project.dependency_enforcement`` -- the blocked-transition policy for
  finish-to-start dependencies (``off``/``warn``/``block``, default
  ``warn``). Existing projects keep the lenient default.
* ``task.is_milestone`` -- a checkpoint flag; a milestone must carry a due
  date, which the task service validates (the column itself is a plain
  boolean).

Both columns are expand-safe: NOT NULL with a server default, so old code
keeps inserting rows during a rolling deploy. The milestone index is built
in-transaction (waived MIG009) for the same startup-lock reason as 0008.
Downgrade drops the milestone index, the check constraint and both columns.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "project",
        sa.Column(
            "dependency_enforcement",
            sa.String(length=16),
            server_default="warn",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "dependency_enforcement",
        "project",
        "dependency_enforcement IN ('off', 'warn', 'block')",
    )
    op.add_column(
        "task",
        sa.Column(
            "is_milestone",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    # Deliberately NOT concurrent (waived MIG009), the same constraint 0008
    # documents: CREATE INDEX CONCURRENTLY waits for every older transaction's
    # xmin horizon to advance, which deadlocks against a second concurrent
    # starter blocked on the startup migration advisory lock. Startup migrates
    # before serving in the single-process deployment, so the in-transaction
    # build is brief and safe. if_not_exists keeps a rerun after a partial
    # failure from dying on "relation already exists".
    # migration-lint: waive MIG009 -- concurrent build deadlocks on the startup advisory lock
    op.create_index(
        op.f("ix_task_project_milestone"),
        "task",
        ["project_id", "is_milestone"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_task_project_milestone"), table_name="task", if_exists=True)
    op.drop_column("task", "is_milestone")
    op.drop_constraint("dependency_enforcement", "project", type_="check")
    op.drop_column("project", "dependency_enforcement")
