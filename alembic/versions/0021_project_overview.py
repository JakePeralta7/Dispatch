"""Project overview and status updates (EAB-98).

Additive migration on the 0020 head (renumbered from the provisional 0017
after the merge queue; 0017-0020 are timeline, dashboards, automations and
approvals):

* ``project_overview`` -- one content row per project: Lexical brief JSON,
  derived brief text, validated key facts, last editor and an optimistic
  ``version``.
* ``project_resource`` -- ordered external links (label + validated http(s)
  URL) with fractional position keys.
* ``project_status_update`` -- the status history (on_track/at_risk/
  off_track/on_hold/complete), rich-text body, version and edit stamp.
* ``comment`` gains a second target: ``task_id`` becomes nullable and the new
  ``status_update_id`` FK points at a status update, with a CHECK enforcing
  exactly one target. Existing rows all keep their task target untouched.
* the ``notification.type`` CHECK gains ``project_update``.

Downgrade removes status-update comments, restores ``comment.task_id``
NOT NULL and drops the new tables (nothing pre-existing is otherwise
altered).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())

#: The 0021 (head) set: every type, including the approvals added by 0020.
_NOTIFICATION_TYPES = (
    "'mention', 'assignment', 'comment', 'due_soon', 'overdue', 'task_update', "
    "'project_update', 'approval_requested', 'approval_decided'"
)
#: The 0020 set restored on downgrade (project_update removed first).
_OLD_NOTIFICATION_TYPES = (
    "'mention', 'assignment', 'comment', 'due_soon', 'overdue', 'task_update', "
    "'approval_requested', 'approval_decided'"
)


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
        "project_overview",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("brief_json", JSONB, nullable=True),
        sa.Column("brief_text", sa.Text(), server_default="", nullable=False),
        sa.Column("key_facts", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.create_table(
        "project_resource",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=150), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("position_key", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_resource_project_id", "project_resource", ["project_id"])
    op.create_table(
        "project_status_update",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body_json", JSONB, nullable=True),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "state IN ('on_track', 'at_risk', 'off_track', 'on_hold', 'complete')",
            name="state",
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["author_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_status_update_project_id", "project_status_update", ["project_id", "id"]
    )

    op.alter_column("comment", "task_id", existing_type=sa.Integer(), nullable=True)
    op.add_column("comment", sa.Column("status_update_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_comment_status_update_id",
        "comment",
        "project_status_update",
        ["status_update_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "single_target", "comment", "num_nonnulls(task_id, status_update_id) = 1"
    )
    # migration-lint: waive MIG009 -- comment rows are bounded per task and
    # Dispatch applies migrations at startup in the single app process before
    # serving, so the brief in-transaction build cannot block live writers
    # (same rationale as the 0003 and 0015 exemptions).
    op.create_index("ix_comment_status_update_id", "comment", ["status_update_id"])

    # migration-lint: waive MIG003 -- the CHECK is only widened (every old
    # value stays valid), so code from the previous release keeps inserting
    # during a rolling deploy; the recreate is the expand half, not a contract.
    op.drop_constraint("type", "notification", type_="check")
    op.create_check_constraint("type", "notification", f"type IN ({_NOTIFICATION_TYPES})")


def downgrade() -> None:
    # The pre-0017 CHECK has no 'project_update' value, so rows produced by
    # this revision must go before it is restored (Postgres validates
    # existing rows). They are delivery records for a feature the downgraded
    # schema no longer knows; email outbox rows reference them only inside a
    # JSON context, never by FK.
    op.execute("DELETE FROM notification WHERE type = 'project_update'")
    op.drop_constraint("type", "notification", type_="check")
    op.create_check_constraint("type", "notification", f"type IN ({_OLD_NOTIFICATION_TYPES})")

    # Status-update comments have no task target; the column becomes NOT NULL
    # again, so they are removed first (the status updates themselves go with
    # the table drop below).
    op.execute("DELETE FROM comment WHERE status_update_id IS NOT NULL")
    op.drop_index("ix_comment_status_update_id", table_name="comment")
    op.drop_constraint("single_target", "comment", type_="check")
    op.drop_constraint("fk_comment_status_update_id", "comment", type_="foreignkey")
    op.drop_column("comment", "status_update_id")
    op.alter_column("comment", "task_id", existing_type=sa.Integer(), nullable=False)

    op.drop_index("ix_project_status_update_project_id", table_name="project_status_update")
    op.drop_table("project_status_update")
    op.drop_index("ix_project_resource_project_id", table_name="project_resource")
    op.drop_table("project_resource")
    op.drop_table("project_overview")
