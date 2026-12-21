"""Project forms, builder fields and submission history.

Additive migration on the 0022 head (renumbered from the provisional 0017
after rebasing onto main's 0017-0022 chain):

* ``form`` -- a project intake definition with task defaults, an optional
  hashed public capability token (plaintext never stored), expiry, submission
  limit/count, confirmation message and redirect.
* ``form_field`` -- ordered builder questions: title, description or one
  enabled project custom field, with label, help text and required flag.
* ``form_submission`` -- immutable intake history: source, status
  (accepted/spam), stored answers and the created task.

Downgrade drops the three tables and nothing pre-existing.

Revision ID: 0023
Revises: 0022
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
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
        "form",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("public_token_hash", sa.String(length=64), nullable=True),
        sa.Column("public_token_prefix", sa.String(length=16), nullable=True),
        sa.Column("token_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("public_token_last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submission_limit", sa.Integer(), nullable=True),
        sa.Column("submission_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "confirmation_message",
            sa.Text(),
            server_default="Thanks! Your request was received.",
            nullable=False,
        ),
        sa.Column("redirect_url", sa.String(length=500), nullable=True),
        sa.Column("default_title", sa.String(length=500), nullable=True),
        sa.Column("default_description", sa.Text(), nullable=True),
        sa.Column("default_priority", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("default_assignee_id", sa.Integer(), nullable=True),
        sa.Column(
            "default_tag_ids",
            JSONB,
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("default_due_days", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "submission_limit IS NULL OR submission_limit > 0",
            name="submission_limit_positive",
        ),
        sa.CheckConstraint(
            "default_due_days IS NULL OR (default_due_days >= 0 AND default_due_days <= 3650)",
            name="default_due_days_range",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["default_assignee_id"], ["user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_token_hash", name="uq_form_public_token_hash"),
    )
    op.create_index("ix_form_project_id", "form", ["project_id"], unique=False)
    op.create_index("ix_form_expires_at", "form", ["expires_at"], unique=False)

    op.create_table(
        "form_field",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("custom_field_id", sa.Integer(), nullable=True),
        sa.Column("label", sa.String(length=150), nullable=False),
        sa.Column("help_text", sa.Text(), nullable=True),
        sa.Column("is_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position_key", sa.Text(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('title', 'description', 'custom_field')", name="kind"),
        sa.CheckConstraint(
            "(kind = 'custom_field') = (custom_field_id IS NOT NULL)",
            name="custom_field_kind_matches_id",
        ),
        sa.ForeignKeyConstraint(["form_id"], ["form.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["custom_field_id"], ["custom_field.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_form_field_custom_field",
        "form_field",
        ["form_id", "custom_field_id"],
        unique=True,
        postgresql_where=sa.text("custom_field_id IS NOT NULL"),
    )
    op.create_index(
        "uq_form_field_builtin_kind",
        "form_field",
        ["form_id", "kind"],
        unique=True,
        postgresql_where=sa.text("custom_field_id IS NULL"),
    )
    op.create_index("ix_form_field_form_id", "form_field", ["form_id"], unique=False)
    op.create_index(
        "ix_form_field_custom_field_id", "form_field", ["custom_field_id"], unique=False
    )

    op.create_table(
        "form_submission",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="accepted", nullable=False),
        sa.Column("values", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("submitted_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("source IN ('public', 'internal')", name="source"),
        sa.CheckConstraint("status IN ('accepted', 'spam')", name="status"),
        sa.ForeignKeyConstraint(["form_id"], ["form.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["submitted_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_form_submission_form_id_id", "form_submission", ["form_id", "id"], unique=False
    )
    op.create_index("ix_form_submission_task_id", "form_submission", ["task_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_form_submission_task_id", table_name="form_submission")
    op.drop_index("ix_form_submission_form_id_id", table_name="form_submission")
    op.drop_table("form_submission")
    op.drop_index("ix_form_field_custom_field_id", table_name="form_field")
    op.drop_index("ix_form_field_form_id", table_name="form_field")
    op.drop_index("uq_form_field_builtin_kind", table_name="form_field")
    op.drop_index("uq_form_field_custom_field", table_name="form_field")
    op.drop_table("form_field")
    op.drop_index("ix_form_expires_at", table_name="form")
    op.drop_index("ix_form_project_id", table_name="form")
    op.drop_table("form")
