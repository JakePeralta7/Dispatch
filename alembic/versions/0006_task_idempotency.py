"""Idempotency ledger for replayable task creation (expand).

Additive migration: creates `task_idempotency`, one row per hashed
``(scope, key)`` storing the first task-creation outcome (status, body,
task id) so a retry with the same ``Idempotency-Key`` replays it instead
of creating a duplicate. The key itself is never stored -- only its
SHA-256 -- and `task_id` deliberately has no foreign key: deleting the
task must not delete the ledger row and resurrect a duplicate on replay.
Rows expire after 7 days and are purged by the retention sweep.

Downgrade drops the table (nothing pre-existing is altered).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "task_idempotency",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope_hash", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", JSONB, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_hash", "key_hash", name="uq_task_idempotency_scope_key"),
    )
    op.create_index(
        op.f("ix_task_idempotency_expires_at"),
        "task_idempotency",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_task_idempotency_expires_at"), table_name="task_idempotency")
    op.drop_table("task_idempotency")
