"""Indexes backing task-list filters and watcher lookup (expand).

Additive migration for EAB-87 (search/filter/sort parity): project-scoped
task predicates on priority, due date and creator, plus a user-first index
on ``task_watcher`` (its primary key leads with task_id) for "tasks I
watch" filters. No column or constraint changes.

The indexes are built in-transaction (waived MIG009): a concurrent build
deadlocks concurrent startup against the migration advisory lock. See
``upgrade()``.

Downgrade drops exactly these four indexes.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-20 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_task_project_priority", "task", ["project_id", "priority"]),
    ("ix_task_project_due_date", "task", ["project_id", "due_date"]),
    ("ix_task_project_creator", "task", ["project_id", "creator_id"]),
    ("ix_task_watcher_user_task", "task_watcher", ["user_id", "task_id"]),
)


def upgrade() -> None:
    # Deliberately NOT concurrent (waived MIG009), same constraint 0004 and
    # 0007 document: CREATE INDEX CONCURRENTLY waits for every older
    # transaction's xmin horizon to advance, which deadlocks against a second
    # concurrent starter blocked on the startup migration advisory lock (its
    # lock-wait transaction never ends until this upgrade releases the lock).
    # Startup migrates before serving in the single-process deployment, so the
    # in-transaction build is brief and safe.
    # if_not_exists: a rerun after a partial failure must not die on
    # "relation already exists".
    for name, table, columns in _INDEXES:
        # migration-lint: waive MIG009 -- concurrent build deadlocks on the startup advisory lock
        op.create_index(
            op.f(name),
            table,
            columns,
            unique=False,
            if_not_exists=True,
        )


def downgrade() -> None:
    for name, table, _columns in reversed(_INDEXES):
        op.drop_index(op.f(name), table_name=table, if_exists=True)
