"""Saved views: layout, sort, grouping, columns, sharing and defaults.

Extends the criteria-only ``saved_filter`` table in place (the old rows and
endpoints keep working) with the full view model:

* ``layout`` -- list, board or calendar presentation;
* ``sort`` / ``group_by`` -- the list-query sort and grouping codecs;
* ``visible_columns`` -- the list-view column allowlist (empty = default);
* ``sharing`` -- private (owner only) or project (readable by the project's
  members; writes stay with the owner and project admins);
* ``version`` -- optimistic concurrency counter for PATCH.

Every existing row is preserved: ``criteria`` is untouched and the new
columns take their defaults (layout list, sharing private, version 1,
empty columns). One legacy value is promoted rather than lost: a
``criteria.custom_sort`` written by the pre-view custom-field sort is
copied into the new ``sort`` column as ``field:<id>:<asc|desc>`` (the
criteria key itself stays), so applying an old saved filter keeps its
field sort.
``saved_view_default`` stores each user's default view per project
(one row per user/project), which is deliberately separate from the view
row so a shared view can be a default without editing its owner's record.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "saved_filter",
        sa.Column("layout", sa.String(length=20), nullable=False, server_default="list"),
    )
    op.add_column("saved_filter", sa.Column("sort", sa.String(length=120)))
    op.add_column("saved_filter", sa.Column("group_by", sa.String(length=120)))
    op.add_column(
        "saved_filter",
        sa.Column(
            "visible_columns",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "saved_filter",
        sa.Column("sharing", sa.String(length=20), nullable=False, server_default="private"),
    )
    op.add_column(
        "saved_filter",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    # Carry the old criteria field sort into the view sort column (the
    # criteria key is preserved untouched; the web also tolerates rows that
    # still only carry it, e.g. filters created by an old client after this
    # migration).
    op.execute(
        """
        UPDATE saved_filter
        SET sort = 'field:' || (criteria->>'custom_sort')
        WHERE criteria ? 'custom_sort'
          AND criteria->>'custom_sort' ~ '^[1-9][0-9]*:(asc|desc)$'
        """
    )
    op.create_check_constraint("layout", "saved_filter", "layout IN ('list', 'board', 'calendar')")
    op.create_check_constraint("sharing", "saved_filter", "sharing IN ('private', 'project')")
    # migration-lint: waive MIG009 -- saved_filter holds a handful of rows per
    # user, and Dispatch applies migrations at startup in the single app process
    # before serving (the same no-fleet rationale as the 0003 exemption), so the
    # brief non-concurrent build cannot block live writers. A concurrent build
    # would need an autocommit block that breaks the advisory-lock startup test.
    op.create_index("ix_saved_filter_project_id", "saved_filter", ["project_id"])
    op.create_table(
        "saved_view_default",
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "view_id",
            sa.Integer(),
            sa.ForeignKey("saved_filter.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_saved_view_default_view_id", "saved_view_default", ["view_id"])


def downgrade() -> None:
    op.drop_index("ix_saved_view_default_view_id", table_name="saved_view_default")
    op.drop_table("saved_view_default")
    op.drop_index("ix_saved_filter_project_id", table_name="saved_filter")
    op.drop_constraint("sharing", "saved_filter", type_="check")
    op.drop_constraint("layout", "saved_filter", type_="check")
    for column in ("version", "sharing", "visible_columns", "group_by", "sort", "layout"):
        op.drop_column("saved_filter", column)
