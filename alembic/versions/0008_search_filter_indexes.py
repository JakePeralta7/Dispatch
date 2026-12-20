"""Indexes backing task-list filters and watcher lookup (expand).

Additive migration for EAB-87 (search/filter/sort parity): project-scoped
task predicates on priority, due date and creator, plus a user-first index
on ``task_watcher`` (its primary key leads with task_id) for "tasks I
watch" filters. No column or constraint changes.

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
    # Pre-existing tables: build concurrently outside a transaction so the
    # index creation never blocks writes (MIG009).
    # if_not_exists: concurrent DDL is not transactional, so a partial
    # failure leaves earlier indexes behind while the revision is not
    # stamped; a rerun must not die on "relation already exists".
    with op.get_context().autocommit_block():
        for name, table, columns in _INDEXES:
            op.create_index(
                op.f(name),
                table,
                columns,
                unique=False,
                if_not_exists=True,
                postgresql_concurrently=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _columns in reversed(_INDEXES):
            op.drop_index(
                op.f(name),
                table_name=table,
                if_exists=True,
                postgresql_concurrently=True,
            )
