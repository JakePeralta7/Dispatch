"""Project and task template libraries plus the instantiation ledger.

Additive migration on the 0011 head:

* ``project_template`` -- a workspace-scoped, named JSON snapshot of a
  project (statuses, boards, custom-field definitions/enablement, tasks with
  relative date offsets, tags and relations).
* ``task_template`` -- a reusable task definition (default fields, subtasks,
  custom-field values, tag names).
* ``template_instantiation`` -- the Idempotency-Key ledger for instantiate
  endpoints (hashed scope/key, request fingerprint, stored response).

Downgrade drops the three tables and nothing pre-existing.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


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
        "project_template",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("source_project_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_project_template_workspace_name"),
    )
    op.create_index(
        "ix_project_template_source_project_id",
        "project_template",
        ["source_project_id"],
        unique=False,
    )

    op.create_table(
        "task_template",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description_json", JSONB, nullable=True),
        sa.Column("priority", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("estimate", sa.Integer(), nullable=True),
        sa.Column("status_name", sa.String(length=100), nullable=True),
        sa.Column("custom_fields", JSONB, nullable=True),
        sa.Column("tag_names", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("subtasks", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_task_template_workspace_name"),
    )
    op.create_table(
        "template_instantiation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope_hash", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", JSONB, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_hash", "key_hash", name="uq_template_instantiation_scope_key"),
    )
    op.create_index(
        "ix_template_instantiation_expires_at",
        "template_instantiation",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_template_instantiation_expires_at", table_name="template_instantiation")
    op.drop_table("template_instantiation")
    op.drop_table("task_template")
    op.drop_index("ix_project_template_source_project_id", table_name="project_template")
    op.drop_table("project_template")
